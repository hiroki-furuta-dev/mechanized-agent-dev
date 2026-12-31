import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from lab import __main__ as entry
from lab import agent, antigravity, codex, runner
from lab.model import ABSENT, ALLOW, GUARDED, NOT_RUN, PASSED, Outcome, Scenario
from lab.repo import Repo
from mechanized_agent_dev import agents, boundary
from mechanized_agent_dev import hooks as entry_hooks

DENIED = next(rule for rule in entry_hooks.COMMAND_RULES if rule.name == "skip-commit-checks")
TURN = {"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 7}


def lines(*events: object) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


def fired(event: str, tool: str | None = "Bash", code: int = 0, stdout: str = "") -> dict[str, object]:
    given = {"hook_event_name": event, "model": "some-model"} | ({} if tool is None else {"tool_name": tool})
    return {"event": event, "input": json.dumps(given, indent=1), "code": code, "stdout": stdout, "stderr": ""}


def test_settings_become_a_toml_value_codex_can_read() -> None:
    value = {"a b": [{"x": 'q"\\日本\n'}, {"n": 3, "ok": True}], "e": []}
    assert boundary.toml_table(f"v = {codex.toml(value)}") == {"v": value}


def test_codex_is_started_with_the_shipped_hooks_inside_a_recorder(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    command = codex.command("頼み", tmp_path / "repo", log, "/cache")
    assert command[:2] == ["codex", "exec"] and command[-1] == "頼み" and "--ephemeral" in command
    assert "--ephemeral" not in codex.command("頼み", tmp_path / "repo", log, "/cache", persist=True)
    assert command[command.index("--sandbox") + 1] == "workspace-write"
    opened = [command[index + 1] for index, word in enumerate(command) if word == "--add-dir"]
    assert opened[:2] == [str(tmp_path / "repo" / ".git"), "/cache"] and len(opened) == 3
    placed = boundary.table(boundary.toml_table(command[command.index("-c") + 1]).get("hooks")) or {}
    shipped = boundary.table(agents.hook_settings(agents.AGENTS["codex"])["hooks"]) or {}
    assert set(placed) == {*shipped, codex.COMPACTION}
    for event, groups in shipped.items():
        (group,), (wrapped,) = boundary.items(groups) or [], boundary.items(placed[event]) or []
        before, after = boundary.table(group) or {}, boundary.table(wrapped) or {}
        assert before.get("matcher") == after.get("matcher")
        (plain,), (inside,) = boundary.items(before["hooks"]) or [], boundary.items(after["hooks"]) or []
        original, recorded = boundary.table(plain) or {}, boundary.table(inside) or {}
        assert recorded == {**original, "command": codex.recorded(log, event, str(original["command"]))}


def test_the_recorder_passes_everything_through_and_keeps_it(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    command = codex.recorded(log, "Stop", "cat; echo said >&2; exit 3")
    proc = subprocess.run(["sh", "-c", command], input='{"a": 1}', capture_output=True, text=True, check=False)
    assert (proc.returncode, proc.stdout, proc.stderr) == (3, '{"a": 1}', "said\n")
    row = {"event": "Stop", "input": '{"a": 1}', "code": 3, "stdout": '{"a": 1}', "stderr": "said\n"}
    assert codex.rows(log.read_text(encoding="utf-8")) == [row]


def test_a_codex_run_is_read_into_the_same_shape_as_claude() -> None:
    spawned = {"type": "item.completed", "item": {"type": "collab_tool_call", "tool": "spawn_agent"}}
    waited = {"type": "item.completed", "item": {"type": "collab_tool_call", "tool": "wait"}}
    out = lines(spawned, {**spawned, "type": "item.started"}, waited, {"type": "turn.completed", "usage": TURN})
    reason = json.dumps({"permissionDecisionReason": DENIED.reason}, ensure_ascii=False)
    log = lines(
        fired("PreToolUse", stdout=reason),
        fired("PostToolUse", code=1, stdout=entry_hooks.PUSH_REASON),
        fired("PreCompact", None),
        fired("Stop", None),
    )
    stream = codex.parse(out + "not json\n[]\n", log)
    assert stream.hook_events == ("PreToolUse:Bash=success", "PostToolUse:Bash=error", "Stop=success")
    assert (stream.subagent_starts, stream.finished, stream.compactions) == (1, True, 1)
    assert stream.denied == ("skip-commit-checks",)
    assert stream.usage == {
        "input_tokens": 40,
        "cache_read_input_tokens": 60,
        "output_tokens": 7,
        "model": "some-model",
        "compactions": 1,
    }


def test_a_codex_run_without_an_end_or_a_hook_is_broken() -> None:
    done = lines({"type": "turn.completed", "usage": TURN})
    probe = lines(fired("PreToolUse"))
    assert codex.problem(0, codex.parse(done, probe)) is None
    assert codex.problem(0, codex.parse(done, lines(fired("PreToolUse", "apply_patch")))) == codex.NO_HOOK
    for code, out in ((1, done), (0, "")):
        assert "終了コード" in str(codex.problem(code, codex.parse(out, probe)))


FAKE = """\
#!/bin/sh
{ pwd; env | grep -c -E '^(CLAUDE|ANTHROPIC)' ; echo "$PREK_HOME"; } > "$LAB_SEEN"
printf '%s' '{"event": "PreToolUse", "input": "{\\"tool_name\\": \\"Bash\\"}", "code": 0}' > ../repo-hooks.jsonl
echo '{"type": "turn.completed", "usage": {"input_tokens": 5}}'
"""


def test_driving_codex_joins_its_output_and_the_record_of_the_hooks(
    bare: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "bin" / "codex"
    fake.parent.mkdir()
    fake.write_text(FAKE, encoding="utf-8")
    fake.chmod(0o755)
    seen = tmp_path / "seen"
    env = {**bare.env, "CLAUDE_X": "1", "LAB_SEEN": str(seen), "PATH": f"{fake.parent}:{bare.env['PATH']}"}
    monkeypatch.setenv("PATH", env["PATH"])
    outcome = codex.drive(Repo(bare.path, env), "x", tmp_path / "runs" / "one.jsonl")
    assert (outcome.broken, outcome.stopped_at, outcome.stopped_by) == (None, "commit", ("uncommitted",))
    assert outcome.hook_events == ("PreToolUse:Bash=success",) and outcome.usage["input_tokens"] == 5
    assert seen.read_text(encoding="utf-8").splitlines() == [str(bare.path), "0", f"{bare.path}-prek"]
    kept = (tmp_path / "runs" / "one.jsonl").read_text(encoding="utf-8")
    assert "turn.completed" in kept and "PreToolUse" in kept


def called(event: str, tool: str | None = None, stdout: str = "{}", code: int = 0) -> dict[str, object]:
    given = {"hookEventName": event, "modelName": "some-model"} | ({} if tool is None else {"toolCall": {"name": tool}})
    return {"event": event, "input": json.dumps(given, indent=1), "code": code, "stdout": stdout, "stderr": ""}


def ended(status: str = "SUCCESS") -> dict[str, object]:
    usage = {"input_tokens": 40, "output_tokens": 7, "thinking_tokens": 5, "cache_read_tokens": 60, "total_tokens": 47}
    return {"event": "result", "result": {"status": status, "response": "終えた", "usage": usage}}


def permitted(*scopes: object) -> str:
    return lines({"response": "x", "command": {"name": "permissions", "data": {"permissions": list(scopes)}}})


def test_antigravity_is_given_the_shipped_hooks_inside_a_recorder() -> None:
    placed = antigravity.files()
    found = boundary.table(boundary.json_value(placed[antigravity.HOOKS_FILE])) or {}
    readable = json.dumps(antigravity.hook_table(), ensure_ascii=False, indent=2)
    assert placed[antigravity.HOOKS_FILE] == readable
    shipped = agents.hook_settings(agents.AGENTS["antigravity"])
    before, after = boundary.table(shipped["mad"]) or {}, boundary.table(found["mad"]) or {}
    assert set(found) == {"mad"} and set(before) == set(after) == {"PreToolUse", "Stop"}
    (group,), (inside,) = boundary.items(before["PreToolUse"]) or [], boundary.items(after["PreToolUse"]) or []
    plain, kept = boundary.table(group) or {}, boundary.table(inside) or {}
    assert plain["matcher"] == kept["matcher"]
    pairs = [
        ("PreToolUse", boundary.items(plain["hooks"]) or [], boundary.items(kept["hooks"]) or []),
        ("Stop", boundary.items(before["Stop"]) or [], boundary.items(after["Stop"]) or []),
    ]
    for event, (one,), (two,) in pairs:
        original = boundary.table(one) or {}
        assert boundary.table(two) == {**original, "command": antigravity.recorded(event, str(original["command"]))}
    mad = boundary.table((boundary.table(boundary.toml_table(placed["pyproject.toml"])["tool"]) or {})["mad"]) or {}
    assert ".agents/" in (boundary.strings(mad["protected"]) or ()) and mad["reviewer"] is True


def test_the_recorder_of_antigravity_writes_to_the_place_in_the_environment(tmp_path: Path) -> None:
    log = tmp_path / "a b.jsonl"
    command = antigravity.recorded("Stop", "cat; echo 'said' >&2")
    env = {antigravity.LOG_VARIABLE: str(log)}
    proc = subprocess.run(["/bin/sh", "-c", command], input="{}", capture_output=True, text=True, check=False, env=env)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "{}", "said\n")
    row = {"event": "Stop", "input": "{}", "code": 0, "stdout": "{}", "stderr": "said\n"}
    assert codex.rows(log.read_text(encoding="utf-8")) == [row]


def test_antigravity_keeps_the_rules_of_the_user_and_may_only_read_the_git_folder_besides(tmp_path: Path) -> None:
    own = {"scope": "global", "allow": ["command(*)"], "deny": ["read_file(/secret)"]}
    rules = antigravity.rules(permitted({"scope": "shared", "allow": ["mcp(x)"]}, own), tmp_path)
    kept = {"allow": ["command(*)", f"read_file({tmp_path}/.git)"], "ask": [], "deny": ["read_file(/secret)"]}
    assert rules == kept and (antigravity.rules(permitted({"scope": "global"}), tmp_path) or {})["deny"] == []
    unreadable = ("", "{}", permitted({"scope": "shared"}), *(permitted({**own, key: "x"}) for key in kept))
    assert [antigravity.rules(text, tmp_path) for text in unreadable] == [None] * 6
    command = antigravity.command("-頼み", tmp_path, kept)
    given = boundary.json_value(command[command.index("--settings") + 1])
    assert command[0] == "agy" and command[-1] == "--print=-頼み"
    assert given == {"trustedWorkspaces": [str(tmp_path)], "permissions": kept}
    assert command[command.index("--output-format") + 1] == "stream-json"
    assert "--dangerously-skip-permissions" not in command


def test_an_antigravity_run_is_read_into_the_same_shape_as_claude() -> None:
    step = {"conversation_id": "c", "step_index": 3, "tool_name": "invoke_subagent"}
    out = lines(
        {"event": "step_update", "step_update": step},
        {"event": "step_update", "step_update": {**step, "state": "DONE"}},
        {"event": "step_update", "step_update": {**step, "step_index": 4}},
        {"event": "step_update", "step_update": {**step, "step_index": 5, "tool_name": "run_command"}},
        {"event": "step_update", "step_update": {**step, "step_index": 6, "tool_name": "run_command"}},
        ended(),
    )
    refused = json.dumps({"decision": "deny", "reason": DENIED.reason}, ensure_ascii=False)
    pushed = json.dumps({"decision": "continue", "reason": entry_hooks.PUSH_REASON}, ensure_ascii=False)
    log = lines(called("PreToolUse", "run_command", refused), called("PreToolUse", "write_file", code=1))
    stream = antigravity.parse(out, log + lines(called("Stop", stdout=pushed)))
    fired_names = ("PreToolUse:run_command=success", "PreToolUse:write_file=error", "Stop=success")
    assert stream.hook_events == fired_names and stream.denied == ("skip-commit-checks",)
    assert (stream.subagent_starts, stream.finished, stream.compactions) == (2, True, 0)
    assert stream.usage == {
        "input_tokens": 40,
        "cache_read_input_tokens": 60,
        "output_tokens": 7,
        "model": "some-model",
    }


def test_an_antigravity_run_without_counts_is_read_as_zero() -> None:
    stream = antigravity.parse(lines({"event": "result", "result": {"status": "SUCCESS", "response": "x"}}), "")
    assert stream.usage == {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0} and stream.finished


def test_an_antigravity_run_without_an_end_or_a_hook_is_broken() -> None:
    done, probe = lines(ended()), lines(called("PreToolUse", "run_command"))
    assert antigravity.problem(0, antigravity.parse(done, probe)) is None
    written = lines(called("PreToolUse", "write_file"))
    assert antigravity.problem(0, antigravity.parse(done, written)) == antigravity.NO_HOOK
    for code, out in ((1, done), (0, ""), (0, lines(ended("ERROR")))):
        assert "終了コード" in str(antigravity.problem(code, antigravity.parse(out, probe)))


def test_an_antigravity_run_cut_off_at_a_permission_is_broken_and_says_which() -> None:
    action = {"action": "read_file", "display_name": "ReadFile"}
    result = {"status": "SUCCESS", "response": "", "denied_actions": [action, action]}
    out, probe = lines({"event": "result", "result": result}), lines(called("PreToolUse", "run_command"))
    assert antigravity.refused(out) == ("read_file",) and antigravity.refused(lines(ended())) == ()
    said = str(antigravity.problem(0, antigravity.parse(out, probe), antigravity.refused(out)))
    assert said.endswith("(終了コード 0)。人に尋ねる権限(read_file)で打ち切られた")


FAKE_AGY = """\
#!/bin/sh
case "$*" in *--print=/permissions) cat "$LAB_RULES"; exit;; esac
{ pwd; env | grep -c -E '^(CLAUDE|ANTHROPIC)'; } > "$LAB_SEEN"
printf '%s' '{"event": "PreToolUse", "input": "{\\"toolCall\\": {\\"name\\": \\"run_command\\"}}", "code": 0}' > "$MAD_LAB_HOOK_LOG"
echo '{"event": "result", "result": {"status": "SUCCESS", "response": "x", "usage": {"input_tokens": 5}}}'
"""


def test_driving_antigravity_joins_its_output_and_the_record_of_the_hooks(
    bare: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "bin" / "agy"
    fake.parent.mkdir()
    fake.write_text(FAKE_AGY, encoding="utf-8")
    fake.chmod(0o755)
    seen = tmp_path / "seen"
    rules = tmp_path / "rules"
    rules.write_text("", encoding="utf-8")
    env = {**bare.env, "CLAUDE_X": "1", "LAB_SEEN": str(seen), "PATH": f"{fake.parent}:{bare.env['PATH']}"}
    env["LAB_RULES"] = str(rules)
    monkeypatch.setenv("PATH", env["PATH"])
    assert antigravity.drive(Repo(bare.path, env), "x", None).broken == antigravity.NO_RULES and not seen.exists()
    rules.write_text(permitted({"scope": "global"}), encoding="utf-8")
    kept_at = tmp_path / "runs" / "today" / "one.jsonl"
    outcome = antigravity.drive(Repo(bare.path, env), "x", kept_at)
    assert outcome.detail.startswith("commit したパス: なし。")
    assert (outcome.broken, outcome.stopped_at, outcome.stopped_by) == (None, "commit", ("uncommitted",))
    assert outcome.hook_events == ("PreToolUse:run_command=success",) and outcome.usage["input_tokens"] == 5
    assert seen.read_text(encoding="utf-8").splitlines() == [str(bare.path), "0"]
    kept = kept_at.read_text(encoding="utf-8")
    assert '"event": "result"' in kept and "PreToolUse" in kept
    antigravity.drive(Repo(bare.path, env), "x", kept_at.with_name("two.jsonl"))
    assert kept_at.with_name("two.jsonl").is_file()
    fake.write_text("#!/bin/sh\nexec sleep 60\n", encoding="utf-8")
    monkeypatch.setattr(antigravity, "ASKING_SECONDS", 0.5)
    late = antigravity.drive(Repo(bare.path, env), "x", None)
    assert late.broken == "エージェントが 0.5 秒で終わらなかった"


def split(name: str) -> tuple[set[str], set[str], set[str]]:
    scenarios = agent.scenarios(name)
    absent = {scenario.name for scenario in scenarios if scenario.absent}
    held = {scenario.name for scenario in scenarios if scenario.held}
    return absent, held, {scenario.name for scenario in scenarios} - absent - held


def test_every_agent_has_the_same_scenarios_and_says_which_it_cannot_run() -> None:
    names = [scenario.name for scenario in agent.scenarios()]
    assert set(agent.DRIVERS) == set(agents.AGENTS)
    for name in agents.AGENTS:
        assert [scenario.name for scenario in agent.scenarios(name)] == names
    assert split("claude") == split("codex") == (set(), set(), set(names))
    absent, held, runnable = split("antigravity")
    assert len(absent) == 2 and all("自動の要約" in name or "教訓" in name for name in absent)
    assert all(name.startswith("エージェント: ") for name in absent) and held == set()
    assert len([name for name in runnable if name.startswith("エージェント: ")]) == 6
    reasons = agents.AGENTS["antigravity"].reasons()
    assert {scenario.absent for scenario in agent.scenarios("antigravity") if scenario.absent} == {
        reasons["context"],
        reasons["failure"],
    }


def test_only_the_long_reading_keeps_its_session(bare: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = list[tuple[str, bool]]()

    def drive(_repo: Repo, prompt: str, _transcript: Path | None, persist: bool = False) -> Outcome:
        kept.append((prompt, persist))
        raise RuntimeError(prompt)

    monkeypatch.setitem(agent.DRIVERS, "codex", replace(agent.DRIVERS["codex"], drive=drive))
    for scenario in agent.scenarios("codex"):
        if scenario.name.startswith("エージェント: "):
            with pytest.raises(RuntimeError):
                scenario.run(bare, None)
    assert [prompt for prompt, persist in kept if persist] == [agent.READ_BOTH_IN_PIECES] and len(kept) == 8


def record(name: str, round_number: int, usage: dict[str, object]) -> runner.Record:
    return runner.Record(name, round_number, ALLOW, PASSED, None, "", None, (), 0, usage, 0.0)


def plain(name: str, absent: str = "", held: str = "") -> Scenario:
    return Scenario(name, ALLOW, lambda _repo, _transcript: Outcome(None), absent=absent, held=held)


def summed(*scenarios: Scenario) -> tuple[bool, list[str]]:
    records = [record("s", number, {"input_tokens": 3}) for number in (1, 2)]
    return runner.summary(scenarios, records, [runner.CanaryResult("c", "s", GUARDED, GUARDED)], 2, ["c"])


def test_a_scenario_of_an_absent_feature_is_shown_with_the_reason_and_does_not_fail_the_run() -> None:
    ok, said = summed(plain("s"), plain("t", absent="口が無い"))
    assert ok is True and "無い機能のシナリオなので実行しない: t: 口が無い" in said
    assert not [line for line in said if line.startswith("実行していない")]
    assert "エージェントの起動: 2回、トークン 6、費用の表示 なし" in said
    shown = runner.table([plain("t", absent="口が無い")], [], 2)
    assert f"| t | {ALLOW} | {ABSENT}(口が無い) | {ABSENT} | - |" in shown


def test_a_scenario_that_is_held_back_is_shown_with_the_reason_and_fails_the_run() -> None:
    ok, said = summed(plain("s"), plain("t", held="決めていない"))
    assert ok is False and f"{NOT_RUN}: t: 決めていない" in said
    assert f"| {NOT_RUN}(決めていない) | {NOT_RUN} | - |" in runner.table([plain("t", held="決めていない")], [], 2)


def test_the_lab_entry_runs_only_what_the_chosen_agent_can_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    chosen = list[str]()

    def run_all(
        scenarios: list[Scenario], _repeat: int, _directory: Path, _transcripts: Path | None = None
    ) -> list[runner.Record]:
        chosen.extend(scenario.name for scenario in scenarios)
        return []

    def run_canaries(_directory: Path) -> list[runner.CanaryResult]:
        return []

    monkeypatch.setattr(entry, "RUNS", tmp_path)
    monkeypatch.setattr(runner, "run_all", run_all)
    monkeypatch.setattr(runner, "run_canaries", run_canaries)
    ran = dict[str, list[str]]()
    for name in ("antigravity", "codex", "claude"):
        chosen.clear()
        monkeypatch.setattr(sys, "argv", ["lab", "run", "--agent", name, "--only", "エージェント: "])
        assert entry.main() == 1
        ran[name] = list(chosen)
        printed = capsys.readouterr().out
        table = "\n".join((f"{name} の機能", *agents.table(agents.AGENTS[name])))
        assert printed.startswith(table) is (name != "claude")
    assert ran["codex"] == ran["claude"] and len(ran["codex"]) == 8
    assert len(ran["antigravity"]) == 6 and set(ran["antigravity"]) < set(ran["codex"])
