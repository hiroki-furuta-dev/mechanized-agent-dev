import datetime
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from mechanized_agent_dev import (
    agents,
    boundary,
    gitio,
    glossary,
    locking,
    review,
    run_report,
    stop,
    systemd,
    tools,
    worktree,
)
from mechanized_agent_dev.model import NO_ISOLATION, SYSTEMD, ConfigError, ReviewSettings, RunSettings
from mechanized_agent_dev.run_report import Record, amount, whole

BEFORE = "開始前"
RUNNING = "実行"
RESULT = "成果"
CHECKING = "検査"
UNRESOLVED = "未解決"
COMMAND_VARIABLE = "MAD_RUN_COMMAND"
CLAUDE = (
    "claude",
    "-p",
    "--output-format",
    "stream-json",
    "--include-hook-events",
    "--verbose",
    "--no-session-persistence",
    "--setting-sources",
    "project",
    "--strict-mcp-config",
    "--allowedTools",
    "Bash,Edit,Write,Read,Glob,Grep",
    "--max-turns",
    "{max_turns}",
    "--max-budget-usd",
    "{max_budget_usd}",
)
NOT_KEPT = "--no-session-persistence"
RESUME = "--resume"
LEAST_BUDGET = 0.01
USUAL_REVIEW = ReviewSettings()
SESSION_PREFIX = "CLAUDE"
SIGN_IN = frozenset(
    {
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_FOUNDRY",
        "CLAUDE_CODE_USE_VERTEX",
    }
)
ALLOWANCES = "MAD_ALLOW_"
FRESH = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
NOTIFY_SECONDS = 60.0
NAME_LIMIT = 40
LINE_LIMIT = 300
SAID_LIMIT = 1000
DETAILS_PER_CHECK = 5
DIRTY_SHOWN = 5
TOKEN_KEYS = (
    ("inputTokens", "input_tokens"),
    ("cacheCreationInputTokens", "cache_creation_input_tokens"),
    ("cacheReadInputTokens", "cache_read_input_tokens"),
    ("outputTokens", "output_tokens"),
)
NO_STOP_HOOK = "終わる前の hook が動いた記録が無い(この変更を検証の係は見ていない)。直し方: uv run mad init が出す残りの手順で、プラグインを入れる"
NO_USAGE = "費用とトークンを読めなかった。費用の上限を超えていないかは、確かめていない"
SAME_MODEL = (
    "実装と同じエージェント(claude)がレビューした。直し方: 別のモデルの目で見るには、--review に別のエージェントを渡す"
)
NO_REPLY = "(返答の文を読めなかった)"
REWRITTEN = "未解決の記録のファイルが、実行の間に書き換えられた。前からあった行も含めて、今ある行を全部載せた"
NO_COMMIT = "commit が1つも無いので、変更を比べる元が無い。直し方: 最初の commit をしてから実行する"
NOT_INCLUDED = "元の作業ツリーに commit していない変更がある。この回は HEAD から始めたので、その変更は入っていない"
SOURCES = "PYTHONPATH"


@dataclass(frozen=True)
class Job:
    text: str
    name: str


@dataclass(frozen=True)
class Ended:
    code: int | None
    out: str
    err: str
    left: str = ""


@dataclass(frozen=True)
class Stream:
    finished: bool = False
    failed: bool = False
    kind: str = ""
    said: str = ""
    errors: str = ""
    turns: int | None = None
    tokens: int | None = None
    cost_usd: float | None = None
    stop_hooks: int = 0
    session: str = ""


@dataclass(frozen=True)
class Checked:
    ok: bool
    failed: tuple[str, ...] = ()
    details: tuple[str, ...] = ()
    trouble: str = ""


@dataclass(frozen=True)
class Snapshot:
    head: str
    dirty: tuple[str, ...]
    diff: str
    unresolved: str


@dataclass(frozen=True)
class Heard:
    lines: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    moved: bool = False
    stream: Stream | None = None


@dataclass(frozen=True)
class Finding:
    stopped_at: str | None = None
    reason: str = ""
    checked: Checked = Checked(True)


@dataclass(frozen=True)
class Work:
    root: Path
    asked: Job
    settings: RunSettings
    checker: Sequence[str]
    arguments: Sequence[str]
    override: str
    standard: bool
    start: str
    at: str
    began: float
    reviewing: ReviewSettings


@dataclass(frozen=True)
class Settled:
    found: Finding
    end: str
    changed: tuple[str, ...]
    unresolved: tuple[str, ...]
    wording: tuple[str, ...]


def one_line(text: str, limit: int = LINE_LIMIT) -> str:
    joined = " ".join(text.split())
    return joined if len(joined) <= limit else f"{joined[:limit]}…"


def spent(began: float, ended: float) -> float:
    return round(ended - began, 2)


def job(text: str, name: str | None) -> Job:
    if not text.strip():
        raise ConfigError(
            "作業の指示が空である。直し方: uv run mad run <指示> か、uv run mad run --file <ファイル> の形で呼ぶ"
        )
    given = one_line(name or "")
    return Job(text, given or one_line(text.strip().splitlines()[0], NAME_LIMIT))


def environment(current: Mapping[str, str]) -> dict[str, str]:
    kept = {
        key: value
        for key, value in current.items()
        if key not in tools.REPOSITORY_VARIABLES
        and key != stop.REVIEWER_FLAG
        and not key.startswith(ALLOWANCES)
        and (key in SIGN_IN or not key.startswith(SESSION_PREFIX))
    }
    return {**kept, **FRESH}


def command(settings: RunSettings, override: str) -> list[str]:
    try:
        words = tuple(shlex.split(override)) or settings.command or CLAUDE
    except ValueError as error:
        raise ConfigError(f"環境変数 {COMMAND_VARIABLE} を読めない: {error}。直し方: 引用符を閉じる") from error
    return [
        word.replace("{max_turns}", str(settings.max_turns)).replace("{max_budget_usd}", f"{settings.max_budget_usd:g}")
        for word in words
    ]


def execute(
    arguments: Sequence[str],
    root: Path,
    env: Mapping[str, str],
    text: str,
    timeout: float,
    isolate: str = NO_ISOLATION,
) -> Ended:
    unit = systemd.unit_name() if isolate == SYSTEMD else ""
    direct = [shutil.which(arguments[0]) or arguments[0], *arguments[1:]]
    left = ""
    with tempfile.TemporaryDirectory() as name:
        given, out, err = (Path(name) / part for part in ("given", "out", "err"))
        given.write_text(text, encoding="utf-8")
        launched = systemd.wrapped(direct, root, env, unit, timeout, Path(name) / "plan") if unit else direct
        with given.open("rb") as reading, out.open("wb") as writing, err.open("wb") as complaining:
            try:
                process = subprocess.Popen(
                    launched,
                    cwd=root,
                    env=dict(os.environ if unit else env),
                    stdin=reading,
                    stdout=writing,
                    stderr=complaining,
                    start_new_session=True,
                    preexec_fn=tools.deadline(timeout),
                )
            except OSError as error:
                return Ended(127, "", f"起動できなかった: {error}")
            code: int | None = None
            try:
                code = process.wait(timeout)
            except subprocess.TimeoutExpired:
                code = None
            finally:
                tools.stop_session(process.pid)
                process.wait()
                if unit and not systemd.stop(unit):
                    left = unit
        return Ended(
            code,
            out.read_text(encoding="utf-8", errors="replace"),
            err.read_text(encoding="utf-8", errors="replace"),
            left,
        )


def tokens_in(event: Mapping[str, object]) -> int | None:
    models = boundary.table(event.get("modelUsage")) or {}
    rows = [(boundary.table(row) or {}, 0) for row in models.values()] or [
        (boundary.table(event.get("usage")) or {}, 1)
    ]
    found = [count for row, side in rows for keys in TOKEN_KEYS if (count := whole(row.get(keys[side]))) is not None]
    return sum(found) if found else None


def read(text: str) -> Stream:
    listed = boundary.json_rows(text)
    fired = sum(
        1
        for event in listed
        if event.get("subtype") == "hook_response" and str(event.get("hook_name")).startswith("Stop")
    )
    results = [event for event in listed if event.get("type") == "result"]
    if not results:
        return Stream(stop_hooks=fired)
    last = results[-1]
    said, session = last.get("result"), last.get("session_id")
    return Stream(
        finished=True,
        failed=last.get("is_error") is True,
        kind=str(last.get("subtype")),
        said=said if isinstance(said, str) else "",
        errors=" / ".join(boundary.strings(last.get("errors")) or ()),
        turns=whole(last.get("num_turns")),
        tokens=tokens_in(last),
        cost_usd=amount(last.get("total_cost_usd")),
        stop_hooks=fired,
        session=session if isinstance(session, str) else "",
    )


def trouble(ended: Ended, stream: Stream, settings: RunSettings, standard: bool) -> str | None:
    if ended.left:
        return (
            f"エージェントの unit が止まったことを確かめられない: {ended.left}。"
            f"直し方: systemctl --user status {ended.left} を見て、残っていれば systemctl --user kill -s KILL {ended.left} で止める"
        )
    if ended.code is None:
        return f"時間の上限({settings.timeout:g} 秒)までに終わらなかったので、止めた"
    if stream.kind == "error_max_turns":
        return f"ターン数の上限({settings.max_turns})に達した"
    over = stream.cost_usd is not None and stream.cost_usd > settings.max_budget_usd
    if stream.kind == "error_max_budget_usd" or over:
        return f"費用の上限({settings.max_budget_usd:g} USD)を超えた(使った費用 {run_report.dollars(stream.cost_usd)})"
    if ended.code != 0 or stream.failed:
        last = (ended.err.strip().splitlines() or [""])[-1]
        told = stream.errors or stream.said or last or "出力に理由が無い"
        return f"エージェントが異常終了した(終了コード {ended.code}): {one_line(told)}"
    if standard and not stream.finished:
        return "エージェントの出力に、終わりの結果の行が無い(途中で切れたか、出力の形が変わった)"
    return None


def check_details(name: str, messages: Sequence[object]) -> list[str]:
    lines = [f"{name}: {one_line(str(message))}" for message in messages[:DETAILS_PER_CHECK]]
    rest = len(messages) - DETAILS_PER_CHECK
    return [*lines, f"{name}: (残りの {rest} 行を省いた)"] if rest > 0 else lines


def examine(checker: Sequence[str], root: Path, start: str, env: dict[str, str], timeout: float) -> Checked:
    arguments = [*checker, "check", "--since", start, "--json"]
    try:
        proc = tools.guarded(arguments, root, env, timeout, None)
    except subprocess.TimeoutExpired:
        return Checked(False, trouble=f"検査が {timeout:g} 秒で終わらなかった")
    try:
        data = boundary.table(boundary.json_value(proc.stdout)) or {}
    except json.JSONDecodeError:
        data = {}
    rows = [boundary.table(row) or {} for row in boundary.items(data.get("checks")) or []]
    failed = [row for row in rows if row.get("ok") is not True]
    if proc.returncode == 0 and data.get("ok") is True and not failed:
        return Checked(True)
    names = tuple(str(row.get("name")) for row in failed)
    details = [
        line
        for row in failed
        for line in check_details(str(row.get("name")), boundary.items(row.get("messages")) or [])
    ]
    told = " / ".join(boundary.strings(data.get("notes")) or ()) or proc.stderr or "検査の出力を読めなかった"
    return Checked(False, names, tuple(details), "" if names else f"検査が結果を出せなかった: {one_line(told)}")


def unresolved_text(root: Path) -> str:
    path = Path(gitio.git_dir(root)) / stop.UNRESOLVED_FILE
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def unresolved_line(line: str) -> str:
    try:
        entry = boundary.table(boundary.json_value(line)) or {}
    except json.JSONDecodeError:
        return one_line(line)
    key, reason, report = entry.get("key"), entry.get("reason"), entry.get("report")
    answer = f" / エージェントの報告: {one_line(report)}" if isinstance(report, str) else ""
    return f"{key}: {one_line(str(reason))}{answer}"


def newly_unresolved(before: str, after: str) -> tuple[str, ...]:
    kept = after.startswith(before)
    lines = (after[len(before) :] if kept else after).splitlines()
    found = tuple(unresolved_line(line) for line in lines if line.strip())
    return found if kept else (REWRITTEN, *found)


def start_problem(root: Path) -> str | None:
    if not gitio.has_ref(root, "HEAD"):
        return NO_COMMIT
    dirty = gitio.changed_worktree(root)
    if not dirty:
        return None
    rest = f" ほか {len(dirty) - DIRTY_SHOWN}件" if len(dirty) > DIRTY_SHOWN else ""
    return (
        f"commit していない変更がある: {', '.join(dirty[:DIRTY_SHOWN])}{rest}。"
        "直し方: commit するか退避してから、もう一度実行する(前からある変更と、エージェントの変更が混ざるのを防ぐ)"
    )


def judge(
    root: Path,
    start: str,
    changed: Sequence[str],
    checker: Sequence[str],
    env: dict[str, str],
    timeout: float,
    unresolved: Sequence[str],
) -> Finding:
    if not changed:
        return Finding(RESULT, "変更が1つも無いまま終わった。エージェントの最後の報告を読む")
    dirty = gitio.changed_worktree(root)
    checked = examine(checker, root, start, env, timeout)
    if not checked.ok:
        return Finding(CHECKING, checked.trouble or f"検査が落ちた: {', '.join(checked.failed)}", checked)
    if dirty:
        return Finding(RESULT, f"commit していない変更が残った: {', '.join(dirty[:DIRTY_SHOWN])}", checked)
    if not gitio.is_ancestor(root, start):
        return Finding(RESULT, "開始の commit が、今のブランチの履歴から無くなった", checked)
    if unresolved:
        return Finding(UNRESOLVED, f"差し戻しか検証の係の指摘が、{len(unresolved)}件、未解決のまま残った", checked)
    return Finding(checked=checked)


def glossary_changes(root: Path, start: str, changed: Sequence[str]) -> tuple[str, ...]:
    if glossary.FILE not in changed:
        return ()
    return glossary.summary(glossary.text_at(root, start), glossary.text_at(root, None))


def notes(stream: Stream, standard: bool) -> tuple[str, ...]:
    return (
        *((NO_USAGE,) if stream.cost_usd is None else ()),
        *((NO_STOP_HOOK,) if standard and stream.finished and not stream.failed and stream.stop_hooks == 0 else ()),
    )


def refused(work: Work, problem: str) -> Record:
    seconds = spent(work.began, time.monotonic())
    return Record(
        work.at,
        work.asked.name,
        False,
        BEFORE,
        problem,
        work.start,
        work.start,
        seconds,
        turns=0,
        tokens=0,
        cost_usd=0.0,
    )


def snapshot(root: Path, start: str) -> Snapshot:
    return Snapshot(
        gitio.commit_of(root, "HEAD"),
        gitio.changed_worktree(root),
        review.worktree(root, start).diff,
        unresolved_text(root),
    )


def feedback(asked: Job, found: review.Review) -> str:
    return (
        f"別のモデル({found.agent})のレビューで以下の指摘があった。正しい指摘は直して commit する。"
        "誤りだと判断した指摘は直さず、その理由を最後の報告に書く。\n\n"
        f"## 指摘\n\n{found.text}\n\n## 元の作業の指示\n\n{asked.text}\n"
    )


def first_words(settings: RunSettings, override: str) -> list[str]:
    words = command(settings, override)
    resumable = settings.review_agent and not override and not settings.command
    return [word for word in words if word != NOT_KEPT] if resumable else words


def again(settings: RunSettings, override: str, first: Stream, kept: bool) -> list[str]:
    left = max(settings.max_budget_usd - (first.cost_usd or 0), LEAST_BUDGET)
    words = first_words(replace(settings, max_budget_usd=left), override)
    return [*words, RESUME, first.session] if kept else words


def together(first: Stream, second: Stream, kept: bool) -> Stream:
    turns = None if first.turns is None or second.turns is None else first.turns + second.turns
    if kept:
        return replace(first, turns=turns, tokens=second.tokens, cost_usd=second.cost_usd)
    tokens = None if first.tokens is None or second.tokens is None else first.tokens + second.tokens
    cost = None if first.cost_usd is None or second.cost_usd is None else first.cost_usd + second.cost_usd
    return replace(first, turns=turns, tokens=tokens, cost_usd=cost)


def heard_lines(found: review.Review, changed: bool, said: str) -> tuple[str, ...]:
    reply = [line for line in said.strip()[:SAID_LIMIT].splitlines() if line.strip()]
    outcome = (
        "指摘の後に、差分が変わった(検査をもう一度流した)"
        if changed
        else "指摘の後も、差分は変わらなかった(指摘が正しいかは、人が確かめる)"
    )
    return (
        f"{found.agent} の指摘:",
        *(f"  {line}" for line in found.findings()),
        f"対応: {outcome}",
        "実装の側の返答:",
        *(f"  {line}" for line in reply or [NO_REPLY]),
    )


def hear(
    root: Path,
    start: str,
    asked: Job,
    settings: RunSettings,
    reviewing: ReviewSettings,
    send: Callable[[str], tuple[Stream, str | None]],
) -> Heard:
    try:
        before = snapshot(root, start)
        found = review.examine(root, review.worktree(root, start), reviewing, settings.review_agent)
    except gitio.GitError as error:
        return Heard(warnings=(f"別のモデルのレビューを受けられなかった: {one_line(str(error))}",))
    if found.code() == 2:
        return Heard(warnings=(f"別のモデル({found.agent})のレビューを受けられなかった: {one_line(found.text)}",))
    if found.kind != stop.FOUND:
        return Heard((f"{found.agent}: 指摘は無い",))
    stream, stopped = send(feedback(asked, found))
    warnings = () if stopped is None else (f"指摘を返した実行が、途中で終わった: {stopped}",)
    try:
        after = snapshot(root, start)
    except gitio.GitError:
        after = None
    changed = after is None or after.diff != before.diff
    return Heard(heard_lines(found, changed, stream.said), warnings, after != before, stream)


def settle(
    root: Path,
    start: str,
    before: str,
    checker: Sequence[str],
    env: dict[str, str],
    timeout: float,
    stopped: str | None,
) -> Settled:
    changed, unresolved, wording, end = tuple[str, ...](), tuple[str, ...](), tuple[str, ...](), ""
    try:
        end = gitio.commit_of(root, "HEAD")
        unresolved = newly_unresolved(before, unresolved_text(root))
        changed = gitio.changed_against(root, start)
        wording = glossary_changes(root, start, changed)
        found = (
            judge(root, start, changed, checker, env, timeout, unresolved)
            if stopped is None
            else Finding(RUNNING, stopped)
        )
    except (gitio.GitError, OSError) as error:
        found = Finding(RUNNING, one_line(f"{stopped or '実行の後に、リポジトリを読めない'}: {error}"))
    return Settled(found, end, changed, unresolved, wording)


def perform(work: Work, tree: Path, env: dict[str, str]) -> Record:
    start, settings = work.start, work.settings
    before = unresolved_text(tree)
    ended = execute(work.arguments, tree, env, work.asked.text, settings.timeout, settings.isolate)
    stream = read(ended.out)
    stopped = trouble(ended, stream, settings, work.standard)
    kept = work.standard and bool(stream.session)

    def reply(text: str) -> tuple[Stream, str | None]:
        told = execute(
            again(settings, work.override, stream, kept), tree, env, text, settings.timeout, settings.isolate
        )
        found = read(told.out)
        spending = replace(found, cost_usd=together(stream, found, kept).cost_usd)
        return found, trouble(told, spending, settings, work.standard)

    outcome = settle(tree, start, before, work.checker, env, settings.check_timeout, stopped)
    heard = Heard()
    if outcome.found.stopped_at is None and settings.review_agent:
        heard = hear(tree, start, work.asked, settings, work.reviewing, reply)
        if heard.moved:
            outcome = settle(tree, start, before, work.checker, env, settings.check_timeout, None)
    total = stream if heard.stream is None else together(stream, heard.stream, kept)
    same = work.standard and settings.review_agent == agents.CLAUDE and bool(heard.lines)
    return Record(
        at=work.at,
        name=work.asked.name,
        ok=outcome.found.stopped_at is None,
        stopped_at=outcome.found.stopped_at,
        reason=outcome.found.reason,
        start_commit=start,
        end_commit=outcome.end,
        seconds=spent(work.began, time.monotonic()),
        failed_checks=outcome.found.checked.failed,
        details=outcome.found.checked.details,
        changed=outcome.changed,
        unresolved=outcome.unresolved,
        warnings=(*notes(total, work.standard), *heard.warnings, *((SAME_MODEL,) if same else ())),
        turns=total.turns,
        tokens=total.tokens,
        cost_usd=total.cost_usd,
        said=stream.said.strip()[:SAID_LIMIT],
        glossary=outcome.wording,
        review=heard.lines,
    )


def held(work: Work, tree: Path, env: dict[str, str]) -> Record:
    with locking.hold(Path(gitio.git_dir(tree)) / locking.FILE) as taken:
        work = replace(work, start=gitio.commit_of(tree, "HEAD"))
        problem = taken or start_problem(tree)
        return perform(work, tree, env) if problem is None else refused(work, problem)


def sourced(env: dict[str, str], root: Path, tree: Path) -> dict[str, str]:
    places = (*worktree.moved(root, tree, sys.path), env.get(SOURCES, ""))
    joined = os.pathsep.join(place for place in places if place)
    return {**env, SOURCES: joined} if joined else env


def leftover(tree: Path) -> tuple[str, ...]:
    try:
        dirty = gitio.changed_worktree(tree)
    except (gitio.GitError, OSError) as error:
        return (f"一時の作業ツリーに残った変更を読めないまま、作業ツリーを消した: {one_line(str(error))}",)
    if not dirty:
        return ()
    shown = ", ".join(dirty[:DIRTY_SHOWN])
    return (f"commit していない変更 {len(dirty)}件を、一時の作業ツリーと一緒に消した: {shown}",)


def settled(record: Record, place: worktree.Place, tip: str, lost: Sequence[str], left: worktree.Left) -> Record:
    strayed = (
        f"作業ブランチ {place.branch} の先頭が、終わったときの commit と違う。"
        f"直し方: 終わったときの commit を残すなら git branch <名前> {record.end_commit} を実行する"
        if record.end_commit and tip != record.end_commit
        else ""
    )
    warnings = (
        *record.warnings,
        *lost,
        *((strayed,) if strayed and not record.ok else ()),
        *((f"commit が増えなかったので、作業ブランチ {place.branch} を消した",) if not left.branch else ()),
        *(
            (
                f"一時の作業ツリーを片付けられなかった: {left.trouble}。直し方: 使っているプロセスを止め、git worktree list を見て消す",
            )
            if left.trouble
            else ()
        ),
    )
    if strayed and record.ok:
        record = replace(record, ok=False, stopped_at=RESULT, reason=strayed)
    return replace(record, branch=left.branch, warnings=warnings)


def separated(work: Work, env: dict[str, str], branch: str | None) -> Record:
    if not work.start:
        return refused(work, NO_COMMIT)
    ahead = (NOT_INCLUDED,) if gitio.changed_worktree(work.root) else ()
    try:
        place = worktree.create(work.root, work.start, branch)
    except gitio.GitError as error:
        return refused(work, f"一時の作業ツリーを作れない: {error}")
    try:
        record = held(work, place.tree, sourced(env, work.root, place.tree))
        lost = leftover(place.tree)
        tip = gitio.commit_of(work.root, f"{worktree.BRANCHES}{place.branch}")
    finally:
        left = worktree.remove(place)
    return settled(record, place, tip, (*ahead, *lost), left)


def run(
    root: Path,
    asked: Job,
    settings: RunSettings,
    checker: Sequence[str],
    branch: str | None = None,
    reviewing: ReviewSettings = USUAL_REVIEW,
) -> Record:
    began = time.monotonic()
    at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    override = os.environ.get(COMMAND_VARIABLE, "")
    arguments = first_words(settings, override)
    standard = not override and not settings.command
    if settings.review_agent:
        review.reviewer(reviewing, settings.review_agent)
    start = gitio.commit_of(root, "HEAD")
    work = Work(root, asked, settings, checker, arguments, override, standard, start, at, began, reviewing)
    problem = systemd.problem(settings.isolate)
    if problem is not None:
        return refused(work, problem)
    env = environment(os.environ)
    return separated(work, env, branch) if settings.worktree else held(work, root, env)


def notify(root: Path, record: Record, settings: RunSettings) -> tuple[bool, str] | None:
    if not settings.notify or (record.ok and not settings.notify_always):
        return None
    payload = json.dumps({**asdict(record), "text": run_report.render(record)}, ensure_ascii=False)
    arguments = [shutil.which(settings.notify[0]) or settings.notify[0], *settings.notify[1:]]
    try:
        proc = tools.guarded(arguments, root, dict(os.environ), NOTIFY_SECONDS, None, payload)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"失敗した: {one_line(str(error))}"
    if proc.returncode != 0:
        return False, f"失敗した(終了コード {proc.returncode}): {one_line(proc.stderr or proc.stdout)}"
    return True, "送った"
