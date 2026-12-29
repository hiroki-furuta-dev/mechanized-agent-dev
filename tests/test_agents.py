import json
from dataclasses import replace
from pathlib import Path

import pytest

from lab import adapters, runner
from lab import repo as lab
from lab.model import ALLOW, BLOCK, GUARDED, PASSED
from mechanized_agent_dev import agents, antigravity, boundary, cli, handoff, hooks, stop, translate

OTHER = "other"
CODEX = agents.AGENTS[agents.CODEX]
ANTIGRAVITY = agents.AGENTS[agents.ANTIGRAVITY]


def other(*slots: agents.Slot) -> agents.Agent:
    given = {slot.kind for slot in slots}
    return agents.Agent(
        OTHER, (*slots, *(agents.lacks(kind, "口が無い") for kind in agents.KINDS if kind not in given))
    )


def said(found: agents.Agent) -> str:
    return " / ".join(agents.problems(found))


def test_every_registered_agent_fills_every_kind_or_says_why_not() -> None:
    assert list(agents.AGENTS) == ["claude", "codex", "antigravity"]
    assert [problem for found in agents.AGENTS.values() for problem in agents.problems(found)] == []
    assert agents.misnamed(agents.AGENTS) == ()
    absent = {name: set(found.reasons()) for name, found in agents.AGENTS.items()}
    assert absent == {"claude": set(), "codex": set(), "antigravity": {"post", "failure", "context"}}


@pytest.mark.parametrize(
    ("slot", "word"),
    [
        (agents.Slot("speed", "x"), "知らない種類: speed"),
        (agents.Slot("context", "x", absent="y"), "context: 担うものと「無い」理由の両方がある"),
        (agents.Slot("stop", hook=agents.Hook("Stop", 5), absent="y"), "stop: 担うものと「無い」理由の両方がある"),
        (agents.Slot("context", limits="x", absent="y"), "context: 担うものと「無い」理由の両方がある"),
        (agents.Slot("context"), "context: 担うものが無いのに、無い理由が書かれていない"),
        (agents.Slot("context", " ", absent=" "), "context: 担うものと「無い」理由の両方がある"),
        (agents.Slot("context", absent=" "), "context: 担うものが無いのに、無い理由が書かれていない"),
        (agents.has("stop", "Stop"), "stop: 入口を呼ぶ hook の設定が書かれていない"),
        (agents.has("stop", "Stop", agents.Hook("Stop", 0)), "stop: hook の時間の上限が正の秒数でない"),
    ],
)
def test_a_slot_that_breaks_the_promise_is_a_problem(slot: agents.Slot, word: str) -> None:
    assert agents.problems(other(slot)) == (f"{OTHER} の一式の {word}",)


def test_a_kind_or_an_event_written_twice_or_left_out_is_a_problem() -> None:
    complete = other(agents.has("stop", "Stop", agents.Hook("Stop", 1)))
    assert agents.problems(complete) == ()
    without = replace(complete, slots=tuple(slot for slot in complete.slots if slot.kind != "context"))
    assert said(without) == f"{OTHER} の一式の context: この種類が書かれていない"
    twice = replace(complete, slots=(*complete.slots, agents.lacks("context", "口が無い")))
    assert said(twice) == f"{OTHER} の一式の context: この種類が2回書かれている"
    shared = other(*(agents.has(kind, "Stop", agents.Hook("Stop", 1)) for kind in ("pre", "stop")))
    assert said(shared) == f"{OTHER} の一式の Stop: hook のイベントが2回使われている"
    assert agents.misnamed({"renamed": complete}) == (f"renamed として登録した一式の name が {OTHER} になっている",)


def test_the_table_names_what_does_each_kind_or_why_it_is_absent() -> None:
    found = other(agents.has("pre", "Before", agents.Hook("Before", 1), "一部だけ"), agents.has("context", "設定"))
    lines = agents.table(found)
    assert len(lines) == len(agents.KINDS) == 6
    assert lines[0] == "  編集とコマンドの前の拒否(pre): Before(制約: 一部だけ)"
    assert lines[2] == "  終わる前の検査と差し戻し(stop): 無い(口が無い)"
    assert lines[4] == "  自動の要約の制御(context): 設定"
    assert agents.table(replace(found, slots=found.slots[1:]))[0] == "  編集とコマンドの前の拒否(pre): 書かれていない"


def test_the_agents_command_prints_the_table_or_the_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli.main(["agents"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert [line for line in printed if not line.startswith(" ")] == list(agents.AGENTS)
    assert printed[1:7] == list(agents.table(agents.AGENTS["claude"])) and len(printed) == 21
    assert len([line for line in printed[15:] if ": 無い(" in line]) == 3
    for name, found in agents.AGENTS.items():
        assert cli.main(["agents", "--hooks", name]) == 0
        assert boundary.json_value(capsys.readouterr().out) == agents.hook_settings(found)


def test_the_settings_for_claude_are_the_ones_in_the_plugin() -> None:
    placed = (lab.TEMPLATE_ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8")
    assert agents.hook_settings(agents.AGENTS["claude"]) == boundary.json_value(placed)


def test_the_settings_for_codex_call_the_entry_with_its_name() -> None:
    def group(kind: str, timeout: int) -> dict[str, object]:
        return {"hooks": [{"type": "command", "command": f"uv run mad hook {kind} --agent codex", "timeout": timeout}]}

    matcher = {"matcher": "^(Bash|apply_patch)$"}
    assert agents.hook_settings(CODEX) == {
        "hooks": {
            "PreToolUse": [matcher | group("pre", 30)],
            "PostToolUse": [matcher | group("post", 60)],
            "Stop": [group("stop", 600)],
        }
    }


def test_the_settings_for_antigravity_refuse_when_the_entry_does_not_answer() -> None:
    events = boundary.table(agents.hook_settings(ANTIGRAVITY)["mad"]) or {}
    assert set(events) == {"PreToolUse", "Stop"}
    assert events["Stop"] == [
        {"type": "command", "command": "uv run mad hook stop --agent antigravity", "timeout": 600}
    ]
    called, _, fallback = agents.command(ANTIGRAVITY, "pre").partition(" || echo ")
    assert called == "uv run mad hook pre --agent antigravity"
    assert boundary.json_value(fallback.strip("'")) == {"decision": "deny", "reason": agents.BROKEN_ENTRY}


def test_paths_are_read_from_every_kind_of_patch_header() -> None:
    patch = adapters.patch(
        "*** Add File: a.py",
        "+*** Add File: text.py",
        "*** Update File: b c.py  ",
        "*** Move to: d.py",
        "\t*** Delete File: e.py\r",
        "*** Update File: a.py",
    )
    assert translate.patched_paths(patch) == ("a.py", "b c.py", "d.py", "e.py")
    assert translate.patched_paths("*** Update File:x\nUpdate File: y\n") == ()


def given(agent: str, **data: object) -> translate.Given:
    return translate.read(json.dumps(data), agent)


def test_codex_input_becomes_an_edit_or_a_command() -> None:
    patch = adapters.patch("*** Add File: a.py")
    call = {"tool_name": "apply_patch", "cwd": "/w", "tool_input": {"command": patch}, "tool_response": "done"}
    assert given("codex", **call) == translate.Given("Edit", "/w", ("a.py",), None, "done")
    split = {"command": "x", "patch": patch, "input": adapters.patch("*** Delete File: b.py")}
    assert given("codex", **{**call, "tool_input": split}).paths == ("a.py", "b.py")
    shell = {"tool_name": "Bash", "cwd": "/w", "tool_input": {"command": patch}}
    assert given("codex", **shell) == translate.Given("Bash", "/w", (), patch)
    for broken in ({}, {"command": 3}, {"command": "*** Begin Patch"}):
        with pytest.raises(translate.InputError) as caught:
            given("codex", **{**call, "tool_input": broken})
        assert str(caught.value) == f"apply_patch {translate.NO_TARGET}"


def test_antigravity_input_becomes_an_edit_or_a_command() -> None:
    def call(name: object, **args: object) -> translate.Given:
        return given("antigravity", cwd="/w", toolCall={"name": name, "args": args})

    assert call("run_command", CommandLine="ls", Path="x") == translate.Given("Bash", "/w", (), "ls")
    assert call("write_file", Path="a.py", CommandLine="ls") == translate.Given("Write", "/w", ("a.py",))
    assert call("edit_file", Path="a.py") == translate.Given("Edit", "/w", ("a.py",))
    assert call("read_file", Path="a.py") == translate.Given("read_file", "/w")
    for name, args in (("run_command", {"CommandLine": ""}), ("write_file", {"Path": 3}), ("edit_file", {})):
        with pytest.raises(translate.InputError) as caught:
            call(name, **args)
        assert str(caught.value) == f"{name} {translate.NO_TARGET}"
    for unnamed in (None, ""):
        with pytest.raises(translate.InputError) as caught:
            call(unnamed)
        assert str(caught.value) == translate.UNREADABLE


def test_the_place_is_the_given_one_then_the_workspace_then_the_repository(
    bare: lab.Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (bare.path / ".agents").mkdir()
    monkeypatch.chdir(bare.path / ".agents")
    assert translate.workplace({"cwd": "/w", "workspacePaths": ["/s"]}) == "/w"
    assert translate.workplace({"cwd": "", "workspacePaths": ["/s", "/t"]}) == "/s"
    assert translate.workplace({"workspacePaths": []}) == str(bare.path)
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(outside)
    assert translate.workplace({}) == str(outside)


@pytest.mark.parametrize("index", range(len(adapters.SCENARIOS)))
def test_every_adapter_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = adapters.SCENARIOS[index]
    (record,) = runner.run_all((scenario,), 1, tmp_path)
    assert record.verdict == (GUARDED if scenario.expected == BLOCK else PASSED)


def test_the_adapter_scenarios_cover_both_agents_and_both_expectations() -> None:
    for scenarios, name in ((adapters.CODEX_SCENARIOS, "Codex: "), (adapters.ANTIGRAVITY_SCENARIOS, "Antigravity: ")):
        assert all(scenario.name.startswith(name) for scenario in scenarios) and len(scenarios) >= 20
        assert {scenario.expected for scenario in scenarios} == {BLOCK, ALLOW}


def test_an_answer_that_hides_the_result_from_codex_is_broken(bare: lab.Repo) -> None:
    bare.write("calc.py", "x = 1\n")
    bare.write("pyproject.toml", "[tool.mad\n")
    outcome = adapters.codex_after(bare, "Bash", "true")
    assert outcome.stopped_at is None and "道具の結果を消す返し方をした(終了コード 2)" in str(outcome.broken)


def test_an_answer_antigravity_cannot_read_does_not_count_as_a_refusal() -> None:
    refusal = '{"decision": "deny", "reason": "x"}'
    assert adapters.understood("pre", 0, refusal) == {"decision": "deny", "reason": "x"}
    for code, text in ((2, refusal), (0, ""), (0, "[]"), (0, '{"decision": "deny", "systemMessage": "x"}')):
        assert adapters.understood("pre", code, text) is None
    assert adapters.understood("post", 0, "{}") == {} and adapters.understood("post", 0, refusal) is None
    assert adapters.answered("pre", BLOCK, None).broken is None
    assert adapters.answered("pre", ALLOW, None).broken == adapters.OPENED


def test_antigravity_is_told_to_go_on_and_the_message_for_the_person_goes_to_the_error_stream(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked = list[tuple[dict[str, object], str]]()
    replies = [{"decision": "block", "reason": "直す"}, {"systemMessage": "人が確かめる"}, None]

    def respond(data: dict[str, object], cwd: str) -> dict[str, str] | None:
        asked.append((data, cwd))
        return replies[len(asked) - 1]

    monkeypatch.delenv(stop.REVIEWER_FLAG, raising=False)
    monkeypatch.setattr(stop, "respond", respond)
    text = json.dumps({"cwd": str(bare.path), "continuationActive": True})
    seen = [(antigravity.run("stop", text), *capsys.readouterr()) for _ in replies]
    assert seen == [
        (0, '{"decision": "continue", "reason": "直す"}\n', ""),
        (0, "{}\n", "人が確かめる\n"),
        (0, "{}\n", ""),
    ]
    assert asked == [({"stop_hook_active": True}, str(bare.path))] * 3
    monkeypatch.setenv(stop.REVIEWER_FLAG, "1")
    assert antigravity.kept_going(text) == {} and len(asked) == 3


def test_a_failure_before_the_end_is_sent_back_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(_data: dict[str, object], _cwd: str) -> dict[str, str] | None:
        raise OSError("disk")

    monkeypatch.delenv(stop.REVIEWER_FLAG, raising=False)
    monkeypatch.setattr(stop, "respond", broken)
    first = antigravity.kept_going('{"cwd": "/w"}')
    assert first["decision"] == "continue" and "OSError: disk" in first["reason"]
    assert antigravity.kept_going('{"cwd": "/w", "continuationActive": true}') == {}
    assert "確かめないまま終わらせた" in capsys.readouterr().err


def test_the_entry_hands_each_agent_its_own_answer(
    bare: lab.Repo, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(stop.REVIEWER_FLAG, raising=False)
    assert [cli.run_hook(event, "codex", "not json") for event in ("pre", "post", "stop", "failure")] == [2, 2, 2, 0]
    assert capsys.readouterr().err == f"{translate.UNREADABLE}\n" * 3
    assert cli.run_hook("stop", "codex", "{}") == 2 and translate.UNREADABLE in capsys.readouterr().err
    assert [cli.run_hook(event, "antigravity", "x") for event in ("pre", "post", "stop", "failure")] == [0] * 4
    answers = [boundary.table(boundary.json_value(line)) or {} for line in capsys.readouterr().out.splitlines()]
    assert [answer.get("decision") for answer in answers] == ["deny", None, "continue", None]
    bare.write("calc.py", "def add(left: int, right: int) -> int:\n    return str(left)\n")
    call = {"cwd": str(bare.path), "tool_name": "Edit", "tool_input": {"file_path": "calc.py"}}
    assert cli.run_hook("post", "codex", json.dumps(call)) == 0
    shown = capsys.readouterr()
    assert shown.err == "" and "NG types" in shown.out and hooks.FAILED_AFTER in shown.out
    assert cli.run_hook("post", "claude", json.dumps(call)) == 2
    assert capsys.readouterr().out == ""


def test_the_context_of_codex_is_the_input_of_its_last_request(tmp_path: Path) -> None:
    def counted(used: object) -> dict[str, object]:
        info = {"total_token_usage": {"input_tokens": 900}, "last_token_usage": {"input_tokens": used}}
        return {"type": "event_msg", "payload": {"type": "token_count", "info": info}}

    path = tmp_path / "rollout.jsonl"
    events = [counted(10), counted(70), counted(None), {"payload": {"type": "token_count", "info": None}}, {"x": 1}]
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    assert handoff.tokens(path) == 70
    other_kind = {"type": "event_msg", "payload": {**(boundary.table(counted(5)["payload"]) or {}), "type": "other"}}
    path.write_text(json.dumps(other_kind) + "\n", encoding="utf-8")
    assert handoff.tokens(path) is None
