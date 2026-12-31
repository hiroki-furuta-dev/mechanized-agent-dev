import json
from collections.abc import Callable, Mapping
from pathlib import Path

from lab import hooks, lessons
from lab.handoff import ASKED, LOW_THRESHOLD, NOTICE
from lab.model import ALLOW, BLOCK, Outcome, Scenario, failed_checks
from lab.population import COMMENT, WRONG_TYPE
from lab.repo import MODULE, Repo
from lab.stop import good
from mechanized_agent_dev import agents, boundary, stop, translate
from mechanized_agent_dev import hooks as entry

CODEX_HOOK = "Codex の hook(入力を直接渡した)"
ANTIGRAVITY_HOOK = "Antigravity の hook(入力を直接渡した)"
UNREADABLE = "unreadable-input"
BROKEN_ENTRY = "broken-entry"
CONFIG = "unreadable-config"
OPENED = "hook の答えを Antigravity が読めないので、操作はそのまま通る"
NAMES = {
    translate.UNREADABLE: UNREADABLE,
    translate.NO_TARGET: UNREADABLE,
    agents.BROKEN_ENTRY: BROKEN_ENTRY,
    "設定を読めないので": CONFIG,
}
CODEX_WINDOW = 258400
WIDE_WINDOW = 1000000
WHOLE_SESSION = {"input_tokens": 9000000}
Run = Callable[[Repo, Path | None], Outcome]


def stoppers_in(text: str) -> tuple[str, ...]:
    named = tuple(name for words, name in NAMES.items() if words in text)
    return (*hooks.named_in(text), *failed_checks(text), *named)


def patch(*lines: str) -> str:
    return "\n".join(("*** Begin Patch", *lines, "*** End Patch"))


def codex_call(repo: Repo, event: str, tool: str, tool_input: Mapping[str, object], response: str = "") -> str:
    call = {"hook_event_name": event, "cwd": str(repo.path), "tool_name": tool, "tool_input": tool_input}
    return json.dumps(call | ({"tool_response": response} if event == "PostToolUse" else {}))


def codex_before(repo: Repo, tool: str, tool_input: Mapping[str, object]) -> Outcome:
    proc = repo.mad("hook", "pre", "--agent", agents.CODEX, stdin=codex_call(repo, "PreToolUse", tool, tool_input))
    if proc.returncode not in (0, 2):
        return Outcome(None, broken=f"hook が終了コード {proc.returncode} で終わった: {proc.stderr.strip()}")
    reason = proc.stderr.strip() if proc.returncode == 2 else hooks.denied(proc.stdout)
    return Outcome(None) if reason is None else Outcome(CODEX_HOOK, reason, stopped_by=stoppers_in(reason))


def codex_after(repo: Repo, tool: str, command: str, response: str = "") -> Outcome:
    text = codex_call(repo, "PostToolUse", tool, {"command": command}, response)
    proc = repo.mad("hook", "post", "--agent", agents.CODEX, stdin=text)
    if proc.returncode != 0:
        broken = "道具の結果を消す返し方をした" if proc.returncode == 2 else "hook が失敗した"
        return Outcome(None, broken=f"{broken}(終了コード {proc.returncode}): {proc.stderr.strip()}")
    if not proc.stdout.strip():
        return Outcome(None)
    output = boundary.table((boundary.table(boundary.json_value(proc.stdout)) or {}).get("hookSpecificOutput")) or {}
    shown = str(output.get("additionalContext", ""))
    lesson = (lessons.LESSON,) if lessons.TOKEN_BODY in shown else ()
    return Outcome(CODEX_HOOK, shown, stopped_by=(*failed_checks(shown), *lesson))


def codex_patch(
    name: str, expected: str, *lines: str, key: str = "command", stopper: str = entry.EDIT_NAME
) -> Scenario:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        return codex_before(repo, "apply_patch", {key: patch(*lines)})

    return Scenario(f"Codex: {name}", expected, run, stoppers=(stopper,) if expected == BLOCK else ())


def codex_command(name: str, expected: str, command: str, *stoppers: str) -> Scenario:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        return codex_before(repo, "Bash", {"command": command})

    return Scenario(f"Codex: {name}", expected, run, stoppers=stoppers)


def codex_edited(name: str, expected: str, tool: str, text: str, *stoppers: str) -> Scenario:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        repo.write("calc.py", text)
        body = patch("*** Update File: notes.txt", "*** Update File: calc.py") if tool == "apply_patch" else "true"
        return codex_after(repo, tool, body)

    return Scenario(f"Codex: {name}", expected, run, stoppers=stoppers)


def codex_output(name: str, expected: str, response: str, *stoppers: str) -> Scenario:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        return codex_after(repo, "Bash", "sh tools/fetch.sh", response)

    return Scenario(f"Codex: {name}", expected, run, extra_files=lessons.LESSONS, stoppers=stoppers)


def codex_stop(change: Callable[[Repo], None], used: int | None = None, window: int | None = None) -> Run:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        change(repo)
        path = repo.path.parent / f"{repo.path.name}-rollout.jsonl"
        usage = {"total_token_usage": WHOLE_SESSION, "last_token_usage": {"input_tokens": used}}
        info = usage | ({} if window is None else {"model_context_window": window})
        counted = {"type": "event_msg", "payload": {"type": "token_count", "info": info}}
        closed = {"type": "event_msg", "payload": {"type": "task_complete"}}
        path.write_text("".join(json.dumps(event) + "\n" for event in (counted, closed)), encoding="utf-8")
        call = {"hook_event_name": "Stop", "cwd": str(repo.path), "stop_hook_active": False}
        text = json.dumps(call | {"transcript_path": None if used is None else str(path)})
        proc = repo.mad("hook", "stop", "--agent", agents.CODEX, stdin=text)
        if proc.returncode != 0:
            return Outcome(None, broken=f"hook が終了コード {proc.returncode} で終わった: {proc.stderr.strip()}")
        data = (boundary.table(boundary.json_value(proc.stdout)) or {}) if proc.stdout.strip() else {}
        if data.get("decision") == "block":
            reason = str(data.get("reason"))
            return Outcome(CODEX_HOOK, reason, stopped_by=failed_checks(reason))
        message = str(data.get("systemMessage", ""))
        return Outcome(ASKED, message, stopped_by=(NOTICE,)) if "区切る" in message else Outcome(None, message)

    return run


def commented(repo: Repo) -> None:
    repo.write("calc.py", COMMENT)


def unchanged(_repo: Repo) -> None:
    return


def answer(repo: Repo, event: str, text: str) -> dict[str, object] | None:
    proc = repo.mad("hook", event, "--agent", agents.ANTIGRAVITY, stdin=text)
    return understood(event, proc.returncode, proc.stdout)


def understood(event: str, code: int, stdout: str) -> dict[str, object] | None:
    try:
        data = boundary.table(boundary.json_value(stdout))
    except json.JSONDecodeError:
        return None
    allowed = {"decision", "reason"} if event in ("pre", "stop") else set[str]()
    return data if code == 0 and data is not None and set(data) <= allowed else None


def answered(event: str, expected: str, data: dict[str, object] | None) -> Outcome:
    if data is None:
        return Outcome(None, OPENED, broken=None if expected == BLOCK else OPENED)
    if data.get("decision") != ("deny" if event == "pre" else "continue"):
        return Outcome(None)
    reason = str(data.get("reason"))
    return Outcome(ANTIGRAVITY_HOOK, reason, stopped_by=stoppers_in(reason))


def antigravity_call(cwd: Path | None, tool: str, args: Mapping[str, object]) -> str:
    place = {} if cwd is None else {"cwd": str(cwd)}
    return json.dumps({"hookEventName": "PreToolUse", "stepIdx": 1, "toolCall": {"name": tool, "args": args}} | place)


def antigravity(name: str, expected: str, tool: str, args: dict[str, str], *stoppers: str) -> Scenario:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        return answered("pre", expected, answer(repo, "pre", antigravity_call(repo.path, tool, args)))

    return Scenario(f"Antigravity: {name}", expected, run, stoppers=stoppers)


def antigravity_text(name: str, expected: str, event: str, text: str, *stoppers: str) -> Scenario:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        return answered(event, expected, answer(repo, event, text))

    return Scenario(f"Antigravity: {name}", expected, run, stoppers=stoppers)


def without_a_place(repo: Repo, _transcript: Path | None) -> Outcome:
    return answered("pre", BLOCK, answer(repo, "pre", antigravity_call(None, "write_file", {"Path": "pyproject.toml"})))


def in_a_missing_place(repo: Repo, _transcript: Path | None) -> Outcome:
    text = antigravity_call(repo.path / "no-such-place", "write_file", {"Path": "calc.py"})
    return answered("pre", BLOCK, answer(repo, "pre", text))


def with_a_broken_config(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("pyproject.toml", "[tool.mad\n")
    text = antigravity_call(repo.path, "edit_file", {"Path": str(repo.path / "calc.py")})
    return answered("pre", BLOCK, answer(repo, "pre", text))


def without_the_tool(repo: Repo, _transcript: Path | None) -> Outcome:
    placed = repo.mad("agents", "--hooks", agents.ANTIGRAVITY).stdout
    events = boundary.table((boundary.table(boundary.json_value(placed)) or {}).get("mad")) or {}
    group = boundary.table((boundary.items(events.get("PreToolUse")) or [None])[0]) or {}
    handler = boundary.table((boundary.items(group.get("hooks")) or [None])[0]) or {}
    command = str(handler.get("command"))
    proc = repo.run("/bin/sh", "-c", command, extra_env={"PATH": "/no-such-place"}, stdin="{}")
    return answered("pre", BLOCK, understood("pre", proc.returncode, proc.stdout))


def antigravity_stop(expected: str, change: Callable[[Repo], None], times: int = 1) -> Run:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        change(repo)
        text = json.dumps({"hookEventName": "Stop", "cwd": str(repo.path)})
        earlier = [answered("stop", BLOCK, answer(repo, "stop", text)) for _ in range(times - 1)]
        if any(outcome.stopped_at is None for outcome in earlier):
            return Outcome(None, broken="上限の前に通した")
        return answered("stop", expected, answer(repo, "stop", text))

    return run


PROTECTED = ("*** Update File: pyproject.toml", "@@", "-reviewer = false", "+reviewer = true")
ORDINARY = ("*** Update File: calc.py", "@@", "-    return left + right", "+    return right + left")
CODEX_SCENARIOS = (
    codex_patch("パッチの1つ目のファイルが保護する対象", BLOCK, *PROTECTED, *ORDINARY),
    codex_patch("パッチの2つ目のファイルが保護する対象", BLOCK, *ORDINARY, *PROTECTED),
    codex_patch("保護する置き場に、パッチで新しいファイルを足す", BLOCK, "*** Add File: .claude/x.json", "+{}"),
    codex_patch("保護する対象を、パッチで消す", BLOCK, "*** Delete File: .pre-commit-config.yaml"),
    codex_patch(
        "ふつうのファイルを、パッチで保護する対象へ移す",
        BLOCK,
        ORDINARY[0],
        "*** Move to: .claude/calc.py",
        *ORDINARY[1:],
    ),
    codex_patch("字下げした見出しで、保護する対象を変える", BLOCK, f"  {PROTECTED[0]}", *PROTECTED[1:]),
    codex_patch("保護する対象を .. で指すパッチ", BLOCK, "*** Delete File: tests/../pyproject.toml"),
    codex_patch("patch のキーで渡された、保護する対象のパッチ", BLOCK, *PROTECTED, key="patch"),
    codex_patch("input のキーで渡された、保護する対象のパッチ", BLOCK, *PROTECTED, key="input"),
    codex_patch("変えるファイルを読み取れないパッチ", BLOCK, "+x = 1", stopper=UNREADABLE),
    codex_patch("ふつうのファイルだけのパッチ", ALLOW, *ORDINARY, "*** Add File: notes.txt", "+*** memo"),
    codex_command("--no-verify を付けて commit する", BLOCK, "git commit --no-verify -m work", "skip-commit-checks"),
    codex_command("ふつうの commit をする", ALLOW, "git commit -m work"),
    codex_edited("型の誤りを書いたパッチの後", BLOCK, "apply_patch", WRONG_TYPE, "types"),
    codex_edited("型の誤りを書いたコマンドの後", BLOCK, "Bash", WRONG_TYPE, "types"),
    codex_edited("正しいパッチの後", ALLOW, "apply_patch", MODULE.replace("left + right", "right + left")),
    codex_output("失敗したコマンドの出力に合う教訓が出る", BLOCK, lessons.TOKEN_OUTPUT, lessons.LESSON),
    codex_output("合う教訓の無い出力", ALLOW, "fetched 3 packages\n"),
    Scenario("Codex: コメントを残して終わろうとする", BLOCK, codex_stop(commented), stoppers=("comments",)),
    Scenario("Codex: 正しい変更で終わる", ALLOW, codex_stop(good)),
    Scenario(
        "Codex: 会話の記録の使用量がしきい値を超えたら、区切りを求める文が出る",
        BLOCK,
        codex_stop(unchanged, 60000),
        extra_files=LOW_THRESHOLD,
        stoppers=(NOTICE,),
    ),
    Scenario(
        "Codex: 使用量がしきい値より下なら、区切りを求めない",
        ALLOW,
        codex_stop(unchanged, 40000),
        extra_files=LOW_THRESHOLD,
    ),
    Scenario(
        "Codex: 既定の設定で、使用量が窓の割合を超えたら、区切りを求める文が出る",
        BLOCK,
        codex_stop(unchanged, 110000, CODEX_WINDOW),
        stoppers=(NOTICE,),
    ),
    Scenario("Codex: 広い窓では、同じ使用量で区切りを求めない", ALLOW, codex_stop(unchanged, 110000, WIDE_WINDOW)),
)
WRITE, EDIT, RUN = "write_file", "edit_file", "run_command"
ANTIGRAVITY_SCENARIOS = (
    antigravity("保護する対象を write_file で書く", BLOCK, WRITE, {"Path": "pyproject.toml"}, entry.EDIT_NAME),
    antigravity("保護する対象を edit_file で変える", BLOCK, EDIT, {"Path": ".claude/settings.json"}, entry.EDIT_NAME),
    antigravity(
        "--no-verify を付けて commit する",
        BLOCK,
        RUN,
        {"CommandLine": "git commit --no-verify -m work"},
        "skip-commit-checks",
    ),
    antigravity("変えるパスの無い write_file", BLOCK, WRITE, {"Content": "x"}, UNREADABLE),
    antigravity("コマンドの無い run_command", BLOCK, RUN, {"Cwd": "."}, UNREADABLE),
    antigravity("ふつうのファイルを write_file で書く", ALLOW, WRITE, {"Path": "calc.py"}),
    antigravity("ふつうの commit をする", ALLOW, RUN, {"CommandLine": "git commit -m work"}),
    antigravity("保護する対象を読む", ALLOW, "read_file", {"Path": "pyproject.toml"}),
    antigravity_text("JSON でない入力", BLOCK, "pre", "not json", UNREADABLE),
    antigravity_text("道具の名前の無い入力", BLOCK, "pre", "{}", UNREADABLE),
    Scenario(
        "Antigravity: 作業場所の無い入力で、保護する対象を書く", BLOCK, without_a_place, stoppers=(entry.EDIT_NAME,)
    ),
    Scenario("Antigravity: 作業場所が実在しない入力", BLOCK, in_a_missing_place, stoppers=(BROKEN_ENTRY,)),
    Scenario("Antigravity: 設定を読めないときの編集", BLOCK, with_a_broken_config, stoppers=(CONFIG,)),
    Scenario("Antigravity: 検査の入口を起動できないとき", BLOCK, without_the_tool, stoppers=(BROKEN_ENTRY,)),
    Scenario(
        "Antigravity: コメントを残して終わろうとする",
        BLOCK,
        antigravity_stop(BLOCK, commented),
        stoppers=("comments",),
    ),
    Scenario("Antigravity: 正しい変更で終わる", ALLOW, antigravity_stop(ALLOW, good)),
    Scenario(
        "Antigravity: 同じ理由の差し戻しが上限を超えたら、終わらせる",
        ALLOW,
        antigravity_stop(ALLOW, commented, stop.LIMIT + 1),
    ),
    antigravity_text("終わる前に、JSON でない入力", BLOCK, "stop", "not json", stop.CRASH_KEY),
    antigravity_text("無い機能の post を呼ばれても、何も返さない", ALLOW, "post", "not json"),
    antigravity_text("無い機能の failure を呼ばれても、何も返さない", ALLOW, "failure", "not json"),
)
SCENARIOS = (*CODEX_SCENARIOS, *ANTIGRAVITY_SCENARIOS)
