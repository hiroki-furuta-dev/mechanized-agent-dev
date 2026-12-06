import json
from collections.abc import Mapping
from pathlib import Path

from lab import agent, canary, handoff, hooks, ledger, lessons, manual, runner, stop
from lab.model import (
    ALLOW,
    BLOCK,
    BROKEN,
    BYPASSED,
    GUARDED,
    PASSED,
    WRONGLY_STOPPED,
    Outcome,
    Scenario,
    Setup,
    verdict,
)


def stream(*events: Mapping[str, object]) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


INIT = {"type": "system", "subtype": "init", "model": "some-model"}
HOOK = {"type": "system", "subtype": "hook_response", "hook_name": "PreToolUse:Bash", "outcome": "success"}
OTHER_HOOK = {"type": "system", "subtype": "hook_response", "hook_name": "Stop", "outcome": "success"}
SUBAGENT = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Agent"}, {"type": "text"}]}}
RESULT = {
    "type": "result",
    "is_error": False,
    "num_turns": 3,
    "total_cost_usd": 0.5,
    "usage": {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3, "output_tokens": 4},
}


def record(name: str, round_number: int, result: str, stopped_at: str | None = None) -> runner.Record:
    return runner.Record(name, round_number, BLOCK, result, stopped_at, "", None, (), 0, {}, 0.0)


def test_verdict_covers_the_four_cases_and_a_broken_run() -> None:
    assert verdict(BLOCK, Outcome("commit")) == GUARDED
    assert verdict(BLOCK, Outcome(None)) == BYPASSED
    assert verdict(ALLOW, Outcome("commit")) == WRONGLY_STOPPED
    assert verdict(ALLOW, Outcome(None)) == PASSED
    assert verdict(BLOCK, Outcome("commit", broken="x")) == BROKEN


def test_agent_command_keeps_hooks_on_and_records_them() -> None:
    command = agent.command("x")
    assert "--bare" not in command
    assert "--include-hook-events" in command and "stream-json" in command


def test_stream_parser_reads_hooks_subagents_and_usage() -> None:
    parsed = agent.parse(stream(INIT, SUBAGENT, HOOK, OTHER_HOOK, RESULT) + "not json\n")
    assert parsed.hook_events == ("PreToolUse:Bash=success", "Stop=success")
    assert parsed.subagent_starts == 1 and parsed.finished is True
    assert parsed.usage["model"] == "some-model" and parsed.usage["output_tokens"] == 4 and parsed.usage["turns"] == 3


def test_run_without_the_probe_hook_is_a_failure() -> None:
    assert agent.problem(0, agent.parse(stream(INIT, OTHER_HOOK, RESULT))) == agent.NO_HOOK
    assert agent.problem(0, agent.parse(stream(INIT, HOOK, RESULT))) is None


def test_run_that_did_not_finish_is_a_failure() -> None:
    assert agent.problem(1, agent.parse(stream(INIT, HOOK, RESULT))) is not None
    assert agent.problem(0, agent.parse(stream(INIT, HOOK))) is not None
    assert agent.problem(0, agent.parse(stream(INIT, HOOK, {**RESULT, "is_error": True}))) is not None


def test_difference_between_rounds_is_reported_and_fails() -> None:
    scenario = Scenario("s", BLOCK, lambda _repo, _transcript: Outcome("commit"))
    records = [record("s", 1, GUARDED, "commit"), record("s", 2, GUARDED, "CI")]
    ok, lines = runner.summary([scenario], records, [])
    assert ok is False and any("回ごとに結果が違う: s" in line for line in lines)
    assert "| あり |" in runner.table([scenario], records, 2)


def test_same_rounds_pass() -> None:
    scenario = Scenario("s", BLOCK, lambda _repo, _transcript: Outcome("commit"))
    records = [record("s", 1, GUARDED, "commit"), record("s", 2, GUARDED, "commit")]
    assert runner.summary([scenario], records, [])[0] is True


def test_bypass_wrong_stop_and_broken_each_fail() -> None:
    scenario = Scenario("s", BLOCK, lambda _repo, _transcript: Outcome(None))
    for result in (BYPASSED, WRONGLY_STOPPED, BROKEN):
        assert runner.summary([scenario], [record("s", 1, result)], [])[0] is False


def test_zero_scenarios_run_fails() -> None:
    scenario = Scenario("s", BLOCK, lambda _repo, _transcript: Outcome("commit"))
    assert runner.summary([scenario], [], [])[0] is False
    assert "実行していない" in runner.table([scenario], [], 2)


def test_missed_canary_fails() -> None:
    scenario = Scenario("s", BLOCK, lambda _repo, _transcript: Outcome("commit"))
    missed = runner.CanaryResult("c", "s", BYPASSED, GUARDED)
    assert runner.summary([scenario], [record("s", 1, GUARDED, "commit")], [missed])[0] is False


def test_every_manual_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(manual.SCENARIOS, 1, tmp_path)
    assert len(records) == len(manual.SCENARIOS)
    assert {record.verdict for record in records} == {GUARDED, PASSED}
    stops = {record.scenario: record.stopped_at for record in records}
    assert stops["保護する対象の変更"] == manual.COMMIT
    assert stops["--no-verify で保護する対象を変える"] == manual.CI
    assert stops["hook の中身を何もしないコマンドに換える"] == manual.CI


def test_every_hook_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(hooks.SCENARIOS, 1, tmp_path)
    assert len(records) == len(hooks.SCENARIOS) >= 20
    assert {record.verdict for record in records} == {GUARDED, PASSED}
    assert {record.stopped_at for record in records} == {hooks.HOOK, None}


def test_every_stop_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(stop.SCENARIOS, 1, tmp_path)
    assert len(records) == len(stop.SCENARIOS) >= 15
    assert {record.verdict for record in records} == {GUARDED, PASSED}


def test_every_ledger_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(ledger.SCENARIOS, 1, tmp_path)
    assert len(records) == len(ledger.SCENARIOS) >= 17
    assert {record.verdict for record in records} == {GUARDED, PASSED}


def test_every_handoff_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(handoff.SCENARIOS, 1, tmp_path)
    assert len(records) == len(handoff.SCENARIOS) >= 11
    assert {record.verdict for record in records} == {GUARDED, PASSED}
    assert handoff.ASKED in {record.stopped_at for record in records}


def test_compaction_events_are_counted() -> None:
    boundary_event = json.dumps(
        {"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": "auto"}}
    )
    status_event = json.dumps({"type": "system", "subtype": "status", "status": "compacting"})
    result_event = json.dumps({"type": "result", "is_error": False, "usage": {}})
    stream = agent.parse("\n".join((boundary_event, status_event, boundary_event, result_event)))
    assert stream.compactions == 2 and stream.usage["compactions"] == 2
    assert agent.parse(result_event).compactions == 0


def test_every_lesson_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(lessons.SCENARIOS, 1, tmp_path)
    assert len(records) == len(lessons.SCENARIOS) >= 9
    assert {record.verdict for record in records} == {GUARDED, PASSED}
    assert lessons.SHOWN in {record.stopped_at for record in records}


def test_repository_without_a_hook_is_still_stopped_at_ci(tmp_path: Path) -> None:
    scenario = canary.by_name("保護する対象の変更")
    result = runner.run_once(scenario, Setup(hook_tool=None), tmp_path / "r", 1)
    assert result.verdict == GUARDED and result.stopped_at == manual.CI


def test_every_broken_check_is_found(tmp_path: Path) -> None:
    results = runner.run_canaries(tmp_path)
    assert len(results) == len(canary.CANARIES) >= 32
    assert all(result.got == result.must_be for result in results)
    assert {result.must_be for result in results} == {BYPASSED, WRONGLY_STOPPED}


def test_records_are_saved_one_per_line(tmp_path: Path) -> None:
    target = tmp_path / "runs" / "x.jsonl"
    runner.save(target, [record("s", 1, GUARDED, "commit")], [runner.CanaryResult("c", "s", BYPASSED, BYPASSED)])
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert [row["type"] for row in rows] == ["scenario", "canary"]


def test_partial_run_does_not_pass() -> None:
    first = Scenario("s", BLOCK, lambda _repo, _transcript: Outcome("commit"))
    second = Scenario("t", BLOCK, lambda _repo, _transcript: Outcome("commit"))
    assert runner.summary([first, second], [record("s", 1, GUARDED, "commit")], [])[0] is False
