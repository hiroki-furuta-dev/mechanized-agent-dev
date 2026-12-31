import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from importlib import resources
from pathlib import Path

from mechanized_agent_dev import boundary, checks, config, gitio, handoff, lessons, passed, tools, translate
from mechanized_agent_dev.checks import ledger
from mechanized_agent_dev.model import Config, ConfigError, Context, Result

REVIEWER_FLAG = "MAD_REVIEWER"
REVIEWER_COMMAND = "MAD_REVIEWER_COMMAND"
DEFAULT_REVIEWER = ("claude", "-p", "--disallowedTools", "*", "--max-turns", "1", "--output-format", "json")
REVIEWER_TIMEOUT_SECONDS = 300
STOP_SECONDS = 540.0
STATE_FILE = "mad-stop-state.json"
UNRESOLVED_FILE = "mad-unresolved.jsonl"
LIMIT = 3
DIFF_LIMIT = 60000
MAIN_BRANCHES = ("main", "master")
REVIEWER_KEY = "reviewer"
REVIEWER_FAILED_KEY = "reviewer-failed"
AGREED = "OK"
FOUND = "NG"
FAILED = "FAILED"
MARKUP = "*`#>_- \t"
SEPARATORS = " :：-、。*`"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
REMOTE = "refs/remotes/origin/"
GIT_KEY = "git"
CRASH_KEY = "hook-crash"
TIME_KEY = "out-of-time"
SKIPPED = "同じ中身が uv run mad check に合格した記録があるので、終わる前の検査は省いた"
CHUNKS = 4
PIECE = re.compile(r"^(?=diff --git |新しいファイル )", re.MULTILINE)
CUT = "\n(このファイルの差分が長いので、ここで切った)\n"
NO_REPORT = "(報告の文が hook に届かなかった。指摘への理由が書かれているかは分からない)"
FAILURES = (
    OSError,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
    RuntimeError,
    subprocess.SubprocessError,
)
LEDGER_HEADING = "## 誤りの台帳(変更の後の全文)"


@dataclass(frozen=True)
class State:
    passed: str = ""
    counts: dict[str, int] = field(default_factory=dict[str, int])
    gave_up: str = ""
    found: str = ""
    finding: str = ""


@dataclass(frozen=True)
class Problem:
    key: str
    reason: str


def state_path(root: Path, name: str) -> Path:
    return Path(gitio.git_dir(root)) / name


def load_state(root: Path) -> State:
    path = state_path(root, STATE_FILE)
    try:
        data = boundary.table(boundary.json_value(path.read_text(encoding="utf-8"))) or {}
    except (FileNotFoundError, json.JSONDecodeError):
        return State()
    counts = boundary.table(data.get("counts")) or {}
    passed, gave_up = data.get("passed"), data.get("gave_up")
    found, finding = data.get("found"), data.get("finding")
    return State(
        passed if isinstance(passed, str) else "",
        {key: value for key, value in counts.items() if isinstance(value, int)},
        gave_up if isinstance(gave_up, str) else "",
        found if isinstance(found, str) else "",
        finding if isinstance(finding, str) else "",
    )


def save_state(root: Path, state: State) -> None:
    state_path(root, STATE_FILE).write_text(json.dumps(asdict(state), ensure_ascii=False), encoding="utf-8")


def base_ref(root: Path) -> str:
    if not gitio.has_ref(root, "HEAD"):
        return EMPTY_TREE
    for name in MAIN_BRANCHES:
        if gitio.has_ref(root, REMOTE + name):
            return gitio.merge_base(root, REMOTE + name)
    branch = gitio.current_branch(root)
    for name in MAIN_BRANCHES:
        if branch != name and gitio.has_ref(root, name):
            return gitio.merge_base(root, name)
    return "HEAD"


def untracked_text(root: Path, changed: tuple[str, ...], tracked_diff: str) -> str:
    parts: list[str] = []
    for path in changed:
        target = root / path
        if f" b/{path}" in tracked_diff or not target.is_file():
            continue
        try:
            parts.append(f"新しいファイル {path}:\n{target.read_text(encoding='utf-8')}")
        except UnicodeDecodeError:
            parts.append(f"新しいファイル {path}: (テキストでない)")
    return "\n".join(parts)


def render(results: tuple[Result, ...]) -> str:
    lines: list[str] = []
    for result in results:
        lines.append(f"{'ok' if result.ok else 'NG'} {result.name} {result.count}件")
        lines.extend(f"    {message}" for message in result.messages)
    return "\n".join(lines)


def reviewer_command() -> list[str]:
    override = os.environ.get(REVIEWER_COMMAND)
    return shlex.split(override) if override else list(DEFAULT_REVIEWER)


def read_answer(answer: str) -> tuple[str, str]:
    lines = answer.strip().splitlines()
    first = lines[0].strip().strip(MARKUP).strip() if lines else ""
    if first.upper().startswith(AGREED):
        return AGREED, ""
    if not first.upper().startswith(FOUND):
        return FAILED, "検証の係の答えの1行目が OK でも NG でもない"
    same_line = first[len(FOUND) :].lstrip(SEPARATORS).strip()
    findings = "\n".join(line.strip() for line in (same_line, *lines[1:]) if line.strip())
    return (FOUND, findings) if findings else (FAILED, "検証の係が NG と答えたが、指摘が無い")


def chunks(diff: str) -> list[str] | None:
    packed, current = list[str](), ""
    for piece in PIECE.split(diff):
        part = piece if len(piece) <= DIFF_LIMIT else piece[: DIFF_LIMIT - len(CUT)] + CUT
        if current and len(current) + len(part) > DIFF_LIMIT:
            packed.append(current)
            current = ""
        current += part
    if current:
        packed.append(current)
    return packed if len(packed) <= CHUNKS else None


def ask_reviewer(root: Path, prompt: str) -> tuple[str, str]:
    try:
        environment = {**os.environ, REVIEWER_FLAG: "1"}
        proc = tools.guarded(reviewer_command(), root, environment, REVIEWER_TIMEOUT_SECONDS, None, prompt)
    except (OSError, subprocess.TimeoutExpired) as error:
        return FAILED, f"検証の係を起動できなかったか、時間の内に終わらなかった: {error}"
    try:
        answer = (boundary.table(boundary.json_value(proc.stdout)) or {}).get("result")
    except json.JSONDecodeError:
        answer = None
    if proc.returncode != 0 or not isinstance(answer, str) or not answer.strip():
        return FAILED, f"検証の係の答えを読めなかった(終了コード {proc.returncode})"
    return read_answer(answer)


def ledger_part(root: Path, changed: tuple[str, ...]) -> str:
    if ledger.LEDGER_FILE not in changed:
        return ""
    return f"\n{LEDGER_HEADING}\n\n{(root / ledger.LEDGER_FILE).read_text(encoding='utf-8')}"


def review(
    root: Path,
    diff: str,
    results: tuple[Result, ...],
    extra: str,
    asking: Callable[[Path, str], tuple[str, str]] = ask_reviewer,
) -> tuple[str, str]:
    guide = (resources.files("mechanized_agent_dev") / "reviewer.prompt").read_text(encoding="utf-8")
    parts = chunks(diff)
    if parts is None:
        return FAILED, f"差分が長く({len(diff)} 文字)、検証の係に {CHUNKS} 回で渡しきれない"

    def ask(number: int, part: str) -> tuple[str, str]:
        split = f"(差分は {len(parts)} 個に分けてある。これは {number} 個目)\n\n" if len(parts) > 1 else ""
        return asking(root, f"{guide}\n## 検査の結果\n\n{render(results)}\n{extra}\n## 差分\n\n{split}{part}\n")

    with ThreadPoolExecutor(CHUNKS) as pool:
        answers = list(pool.map(ask, range(1, len(parts) + 1), parts))
    for kind, text in answers:
        if kind == FAILED:
            return FAILED, text
    findings = [text for kind, text in answers if kind == FOUND]
    return (FOUND, "\n".join(findings)) if findings else (AGREED, "")


def indented(text: str) -> str:
    return "\n".join(f"    {line}" for line in text.splitlines())


def examine(
    root: Path, loaded: Config, before: str, changed: tuple[str, ...], diff: str, skipped: bool = False
) -> Problem | None:
    selected = checks.selected(loaded, root=root)
    context = Context(root, loaded, changed, False, frozenset(selected), before_ref=before)
    results = () if skipped else tuple(run(context) for run in selected.values())
    failed = [result for result in results if not result.ok]
    if failed:
        key = "checks:" + ",".join(result.name for result in failed)
        fix = "終わる前の検査が落ちた。上の直し方に従って直してから終わる。確かめるには uv run mad check を実行する"
        advice = lessons.advice(root, render(tuple(failed)), "stop")
        return Problem(key, f"{render(tuple(failed))}\n{fix}" + (f"\n{advice}" if advice else ""))
    if not loaded.reviewer:
        return None
    kind, text = review(root, diff, results, ledger_part(root, changed))
    if kind == AGREED:
        return None
    if kind == FOUND:
        fix = (
            "検証の係が差分に指摘を付けた。指摘を1件ずつ確かめ、正しい指摘は直す。"
            "誤りだと判断した指摘のためにコードは変えない。直すものが残っていなければ、何も変えずに、"
            "指摘ごとの理由を最後の報告に書いて、もう一度終わる(係は呼び直さず、指摘と報告を並べて人に知らせる)"
        )
        return Problem(REVIEWER_KEY, f"NG {REVIEWER_KEY}\n{indented(text)}\n{fix}")
    fix = (
        "検証の係が答えを返さなかったので、この変更はまだ確かめられていない。"
        f"直し方: 変更はそのままにして、もう一度終わる(検証の係を呼び直す)。同じ失敗が {LIMIT} 回を超えたら、人に知らせて終わる"
    )
    return Problem(REVIEWER_FAILED_KEY, f"NG {REVIEWER_FAILED_KEY}\n{indented(text)}\n{fix}")


def out_of_time(before: str) -> Problem:
    return Problem(
        TIME_KEY,
        f"NG {TIME_KEY}\n    検査と検証の係が {round(STOP_SECONDS)} 秒で終わらなかったので、途中で止めた。この変更はまだ確かめられていない\n"
        f"直し方: uv run mad check --since {before} を、最後まで実行する(時間の上限は無い。長くかかるときは、裏で実行して終わりを待つ)。"
        "合格したら、何も変えずにもう一度終わる(同じ中身なら、終わる前の検査は省き、検証の係だけを呼ぶ)",
    )


def note_unresolved(root: Path, problem: Problem, count: int, **extra: str) -> None:
    line = json.dumps({"key": problem.key, "count": count, "reason": problem.reason, **extra}, ensure_ascii=False)
    with state_path(root, UNRESOLVED_FILE).open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def push_back(root: Path, state: State, problem: Problem, fingerprint: str) -> dict[str, str]:
    count = state.counts.get(problem.key, 0) + 1
    if count > LIMIT:
        note_unresolved(root, problem, count)
        save_state(root, State("", {}, fingerprint))
        message = f"同じ理由での差し戻しが {LIMIT} 回を超えたので、直らないまま終わらせた。人が確かめる: {problem.key}\n{problem.reason}"
        return {"systemMessage": message}
    pending = (fingerprint, problem.reason) if problem.key == REVIEWER_KEY else ("", "")
    save_state(root, State("", {**state.counts, problem.key: count}, "", *pending))
    return {"decision": "block", "reason": f"{problem.reason}\n(同じ理由での差し戻し {count}/{LIMIT} 回目)"}


def left_as_it_is(root: Path, state: State, report: str) -> dict[str, str]:
    shown = report.strip() or NO_REPORT
    note_unresolved(root, Problem(REVIEWER_KEY, state.finding), state.counts.get(REVIEWER_KEY, 1), report=shown)
    save_state(root, State("", {}, state.found))
    message = (
        "検証の係の指摘の後、差分を変えずに終わった。指摘が正しいかは、人が確かめる: "
        f"{REVIEWER_KEY}\n{state.finding}\n--- エージェントの最後の報告 ---\n{shown}"
    )
    return {"systemMessage": message}


def decide(root: Path, report: str = "") -> dict[str, str] | None:
    try:
        loaded = config.load(root)
    except ConfigError as error:
        return {"decision": "block", "reason": str(error)}
    state = load_state(root)
    try:
        before = base_ref(root)
        changed = gitio.changed_against(root, before)
        tracked = gitio.diff_text(root, before)
    except gitio.GitError as error:
        fix = "終わる前の検査が、git から変更を読めなかったので、この変更はまだ確かめられていない"
        return push_back(root, state, Problem(GIT_KEY, f"NG {GIT_KEY}\n    {error}\n{fix}"), "")
    if not changed:
        return None
    diff = tracked + untracked_text(root, changed, tracked)
    fingerprint = hashlib.sha256(diff.encode("utf-8")).hexdigest()
    if fingerprint in (state.passed, state.gave_up):
        return None
    if fingerprint == state.found:
        return left_as_it_is(root, state, report)
    skipped = passed.key(root, before) in passed.recorded(root)
    try:
        with tools.within(STOP_SECONDS):
            problem = examine(root, loaded, before, changed, diff, skipped)
    except tools.OutOfTimeError:
        problem = out_of_time(before)
    if problem is None:
        after = gitio.diff_text(root, before)
        settled = after + untracked_text(root, gitio.changed_against(root, before), after)
        save_state(root, State(hashlib.sha256(settled.encode("utf-8")).hexdigest()))
        return {"systemMessage": SKIPPED} if skipped else None
    if skipped:
        problem = Problem(problem.key, f"{problem.reason}\n({SKIPPED})")
    return push_back(root, state, problem, fingerprint)


def crashed(error: Exception, again: bool) -> dict[str, str]:
    reason = (
        f"NG {CRASH_KEY}\n    {type(error).__name__}: {error}\n"
        "終わる前の検査が途中で失敗したので、この変更はまだ確かめられていない。"
        "直し方: uv run mad check を実行して検査の結果を確かめ、もう一度終わる。同じ失敗が続くなら、上の文を人に知らせる"
    )
    if again:
        return {
            "systemMessage": f"終わる前の検査が続けて失敗したので、確かめないまま終わらせた。人が確かめる: {reason}"
        }
    return {"decision": "block", "reason": reason}


def with_context_notice(root: Path, data: dict[str, object], decision: dict[str, str] | None) -> dict[str, str] | None:
    try:
        loaded = config.load(root)
    except ConfigError:
        return decision
    notice = handoff.notice(root, data.get("transcript_path"), data.get("session_id"), loaded)
    if notice is None:
        return decision
    before = (decision or {}).get("systemMessage")
    return {"systemMessage": f"{before}\n{notice}" if before else notice}


def respond(data: dict[str, object], cwd: str) -> dict[str, str] | None:
    try:
        root = gitio.root(Path(cwd))
    except gitio.GitError:
        return None
    try:
        report = data.get("last_assistant_message")
        decision = decide(root, report if isinstance(report, str) else "")
    except FAILURES as error:
        decision = crashed(error, data.get("stop_hook_active") is True)
    if decision is None or "decision" not in decision:
        decision = with_context_notice(root, data, decision)
    return decision


def reviewing() -> bool:
    return os.environ.get(REVIEWER_FLAG) == "1"


def stop(text: str) -> int:
    if reviewing():
        return 0
    try:
        data = translate.read_table(text)
    except translate.InputError as error:
        print(error, file=sys.stderr)
        return 2
    cwd = data.get("cwd")
    if not isinstance(cwd, str):
        print(translate.UNREADABLE, file=sys.stderr)
        return 2
    decision = respond(data, cwd)
    if decision is not None:
        print(json.dumps(decision, ensure_ascii=False))
    return 0
