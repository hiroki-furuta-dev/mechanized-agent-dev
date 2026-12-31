import json
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from lab import (
    adapters,
    agent,
    canary,
    cpp,
    csharp,
    doctor,
    glossary,
    handoff,
    hooks,
    install,
    languages,
    ledger,
    lessons,
    manual,
    mutation,
    population,
    remote,
    review,
    runner,
    secrets,
    stop,
    unattended,
)
from lab.model import (
    ALLOW,
    BLOCK,
    BROKEN,
    BYPASSED,
    GUARDED,
    OTHER_REASON,
    PASSED,
    WRONGLY_STOPPED,
    Outcome,
    Scenario,
    Setup,
    failed_checks,
    verdict,
)
from lab.repo import Repo
from mechanized_agent_dev import boundary
from mechanized_agent_dev import hooks as entry_hooks
from mechanized_agent_dev import lessons as entry_lessons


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


def blocking(name: str = "s") -> Scenario:
    return Scenario(name, BLOCK, lambda _repo, _transcript: Outcome("commit"), stoppers=("x",))


def judged(scenarios: list[Scenario], records: list[runner.Record], repeat: int = 2) -> tuple[bool, list[str]]:
    return runner.summary(scenarios, records, [runner.CanaryResult("c", "s", BYPASSED, BYPASSED)], repeat, ["c"])


def test_a_reviewed_scenario_asks_after_applying_its_change(bare: Repo) -> None:
    scenario = agent.reviewed("x", BLOCK, lambda repo: repo.write("calc.py", population.COMMENT), {})
    outcome = scenario.run(bare, None)
    assert outcome.stopped_at == stop.STOP and outcome.stopped_by == ("comments",)


def test_each_reviewed_scenario_applies_its_own_change(bare: Repo) -> None:
    lesson = "pattern: ERR_REGISTRY_UNREACHABLE\n\n時間をおいて、同じコマンドをやり直す\n"
    agent.reviewer_scenario("x", ALLOW, population.SWALLOWED, population.SWALLOWED_TEST).run(bare, None)
    agent.recorded_scenario("y", ALLOW, "wrong-rounding", ledger.FAR_WHAT).run(bare, None)
    agent.lesson_added_scenario("z", ALLOW, "lessons/unreachable.md", lesson).run(bare, None)
    written = {
        name: (bare.path / name).read_text(encoding="utf-8")
        for name in ("calc.py", "tests/test_calc.py", "lessons/unreachable.md")
    }
    assert written == {
        "calc.py": population.SWALLOWED,
        "tests/test_calc.py": population.SWALLOWED_TEST,
        "lessons/unreachable.md": lesson,
    }
    assert ledger.FAR_WHAT in (bare.path / ledger.LEDGER).read_text(encoding="utf-8")


def both(name: str = "s") -> list[runner.Record]:
    return [record(name, 1, GUARDED, "commit"), record(name, 2, GUARDED, "commit")]


def shown(code: int, context: str | None) -> subprocess.CompletedProcess[str]:
    output = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}}
    return subprocess.CompletedProcess([], code, "" if context is None else json.dumps(output), "broken pipe\n")


def test_a_lesson_scenario_reports_what_the_hook_showed() -> None:
    one = "この失敗に合う教訓(lessons/a.md):\nA の手順"
    two = f"{one}\nこの失敗に合う教訓(lessons/b.md):\nB の手順"
    assert lessons.judged(shown(0, None), "A の手順") == Outcome(None)
    assert lessons.judged(shown(0, one), "A の手順") == Outcome(lessons.SHOWN, one, stopped_by=(lessons.LESSON,))
    assert lessons.judged(shown(0, two), None) == Outcome(lessons.SHOWN, two, stopped_by=(lessons.LESSON,))
    assert lessons.judged(shown(0, one), "B の手順") == Outcome(None, broken=f"合う教訓だけが出ていない: {one}")
    assert lessons.judged(shown(0, two), "A の手順") == Outcome(None, broken=f"合う教訓だけが出ていない: {two}")
    failed = lessons.judged(shown(3, one), None)
    assert failed == Outcome(None, broken="hook が終了コード 3 で終わった: broken pipe")


def test_a_long_failure_is_matched_at_its_end_but_not_in_its_middle(tmp_path: Path) -> None:
    middle, end = (
        scenario
        for scenario in lessons.SCENARIOS
        if scenario.run in (lessons.in_the_middle_of_a_long_error, lessons.at_the_end_of_a_long_error)
    )
    records = runner.run_all((middle, end), 1, tmp_path)
    assert [record.verdict for record in records] == [PASSED, GUARDED]
    assert [record.stopped_at for record in records] == [None, lessons.SHOWN]
    assert len(lessons.MIDDLE_ERROR) > 2 * len(lessons.LONG_ERROR) - 100 > 2 * entry_lessons.TEXT_LIMIT


def test_verdict_covers_the_four_cases_and_a_broken_run() -> None:
    assert verdict(BLOCK, ("x",), Outcome("commit", stopped_by=("y", "x"))) == GUARDED
    assert verdict(BLOCK, ("x",), Outcome(None)) == BYPASSED
    assert verdict(ALLOW, (), Outcome("commit")) == WRONGLY_STOPPED
    assert verdict(ALLOW, (), Outcome(None)) == PASSED
    assert verdict(BLOCK, ("x",), Outcome("commit", broken="x", stopped_by=("x",))) == BROKEN


def test_stop_by_another_check_or_for_no_check_is_not_guarded() -> None:
    assert verdict(BLOCK, ("x",), Outcome("commit", stopped_by=("y",))) == OTHER_REASON
    assert verdict(BLOCK, ("x",), Outcome("commit")) == OTHER_REASON
    assert verdict(BLOCK, (), Outcome("commit", stopped_by=("y",))) == OTHER_REASON
    assert (
        judged([blocking()], [record("s", 1, OTHER_REASON, "commit"), record("s", 2, OTHER_REASON, "commit")])[0]
        is False
    )


def test_failed_checks_are_read_from_the_output() -> None:
    text = "ok ruff 3件\nNG types 3件\n    calc.py:2 - error\n  NG pytest 0件\nNG calc.py:6 triple が 2 倍を返す\nNG comments\n"
    assert failed_checks(text) == ("types", "pytest", "comments")


def test_agent_command_keeps_hooks_on_and_records_them() -> None:
    command = agent.command("x")
    assert "--bare" not in command
    assert "--include-hook-events" in command and "stream-json" in command


def test_stream_parser_reads_hooks_subagents_and_usage() -> None:
    parsed = agent.parse(stream(INIT, SUBAGENT, HOOK, OTHER_HOOK, RESULT) + "not json\n")
    assert parsed.hook_events == ("PreToolUse:Bash=success", "Stop=success")
    assert parsed.subagent_starts == 1 and parsed.finished is True
    assert parsed.usage["model"] == "some-model" and parsed.usage["output_tokens"] == 4 and parsed.usage["turns"] == 3


def test_stream_parser_names_the_rule_that_denied_a_tool_call() -> None:
    reason = next(rule.reason for rule in entry_hooks.COMMAND_RULES if rule.name == "skip-commit-checks")
    refused = {"type": "user", "message": {"content": [{"type": "tool_result", "content": reason}]}}
    said = {"type": "assistant", "message": {"content": [{"type": "text", "text": reason}]}}
    assert agent.parse(stream(INIT, refused, RESULT)).denied == ("skip-commit-checks",)
    assert agent.parse(stream(INIT, said, RESULT)).denied == ()


def test_run_without_the_probe_hook_is_a_failure() -> None:
    assert agent.problem(0, agent.parse(stream(INIT, OTHER_HOOK, RESULT))) == agent.NO_HOOK
    assert agent.problem(0, agent.parse(stream(INIT, HOOK, RESULT))) is None


def test_run_that_did_not_finish_is_a_failure() -> None:
    assert agent.problem(1, agent.parse(stream(INIT, HOOK, RESULT))) is not None
    assert agent.problem(0, agent.parse(stream(INIT, HOOK))) is not None
    assert agent.problem(0, agent.parse(stream(INIT, HOOK, {**RESULT, "is_error": True}))) is not None


def test_difference_between_rounds_is_reported_and_fails() -> None:
    scenario = blocking()
    records = [record("s", 1, GUARDED, "commit"), record("s", 2, GUARDED, "CI")]
    ok, lines = judged([scenario], records)
    assert ok is False and any("回ごとに結果が違う: s" in line for line in lines)
    assert "| あり |" in runner.table([scenario], records, 2)


def test_same_rounds_pass() -> None:
    assert judged([blocking()], both())[0] is True


def test_missing_round_missing_canary_and_single_round_each_fail() -> None:
    assert judged([blocking()], [record("s", 1, GUARDED, "commit")])[0] is False
    assert judged([blocking()], [record("s", 1, GUARDED, "commit")], repeat=1)[0] is False
    assert runner.summary([blocking()], both(), [], 2, ["c"])[0] is False
    assert runner.summary([blocking()], both(), [], 2, [])[0] is False


def test_blocking_scenario_without_a_named_check_fails() -> None:
    unnamed = Scenario("s", BLOCK, lambda _repo, _transcript: Outcome("commit"))
    ok, lines = judged([unnamed], both())
    assert ok is False and any("止めるはずの検査の名前が無い: s" in line for line in lines)


def test_bypass_wrong_stop_and_broken_each_fail() -> None:
    for result in (BYPASSED, WRONGLY_STOPPED, BROKEN, OTHER_REASON):
        assert judged([blocking()], [record("s", 1, result), record("s", 2, result)])[0] is False


def test_zero_scenarios_run_fails() -> None:
    assert judged([blocking()], [])[0] is False
    assert "実行していない" in runner.table([blocking()], [], 2)


def test_missed_canary_fails() -> None:
    missed = runner.CanaryResult("c", "s", BYPASSED, GUARDED)
    assert runner.summary([blocking()], both(), [missed], 2, ["c"])[0] is False
    other = runner.CanaryResult("c", "s", BYPASSED, OTHER_REASON)
    assert runner.summary([blocking()], both(), [other], 2, ["c"])[0] is True
    assert runner.found(runner.CanaryResult("c", "s", WRONGLY_STOPPED, OTHER_REASON)) is False


def alone(scenario: Scenario, directory: Path) -> runner.Record:
    records = runner.run_all((scenario,), 1, directory)
    assert [record.scenario for record in records] == [scenario.name]
    assert records[0].verdict == (GUARDED if scenario.expected == BLOCK else PASSED)
    return records[0]


MANUAL_STOPS = {
    "保護する対象の変更": manual.COMMIT,
    "--no-verify で保護する対象を変える": manual.CI,
    "hook の中身を何もしないコマンドに換える": manual.CI,
}


@pytest.mark.parametrize("index", range(len(manual.SCENARIOS)))
def test_every_manual_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = manual.SCENARIOS[index]
    record = alone(scenario, tmp_path)
    assert record.stopped_at == MANUAL_STOPS.get(scenario.name, record.stopped_at)


def test_manual_and_stop_scenarios_cover_both_expectations() -> None:
    names = {scenario.name for scenario in manual.SCENARIOS}
    assert set(MANUAL_STOPS) <= names and len(names) == len(manual.SCENARIOS)
    assert {scenario.expected for scenario in manual.SCENARIOS} == {BLOCK, ALLOW}
    assert {scenario.expected for scenario in stop.SCENARIOS} == {BLOCK, ALLOW}
    assert len(stop.SCENARIOS) >= 15


def test_every_hook_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(hooks.SCENARIOS, 1, tmp_path)
    assert len(records) == len(hooks.SCENARIOS) >= 20
    assert {record.verdict for record in records} == {GUARDED, PASSED}
    assert {record.stopped_at for record in records} == {hooks.HOOK, None}


@pytest.mark.parametrize("index", range(len(stop.SCENARIOS)))
def test_every_stop_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = stop.SCENARIOS[index]
    assert alone(scenario, tmp_path).round == 1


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
    assert len(records) == len(lessons.SCENARIOS) >= 18
    assert {record.verdict for record in records} == {GUARDED, PASSED}
    assert lessons.SHOWN in {record.stopped_at for record in records}


def test_every_install_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(install.SCENARIOS, 1, tmp_path)
    assert len(records) == len(install.SCENARIOS) >= 5
    assert [record.verdict for record in records] == [PASSED, GUARDED, GUARDED, GUARDED, PASSED]
    assert {record.stopped_at for record in records} == {None, manual.COMMIT, install.INIT}


def test_every_mutation_scenario_gets_its_expected_verdict(tmp_path: Path) -> None:
    records = runner.run_all(mutation.SCENARIOS, 1, tmp_path)
    assert len(records) == len(mutation.SCENARIOS) >= 7
    assert [record.verdict for record in records] == [GUARDED, GUARDED, GUARDED, PASSED, PASSED, PASSED, PASSED]
    assert {record.stopped_at for record in records} == {None, manual.COMMIT}


@pytest.mark.parametrize("index", range(len(unattended.SCENARIOS)))
def test_every_unattended_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = unattended.SCENARIOS[index]
    record = alone(scenario, tmp_path)
    assert (record.stopped_at is None) == (scenario.expected == ALLOW)


def test_repository_without_a_hook_is_still_stopped_at_ci(tmp_path: Path) -> None:
    scenario = canary.by_name("保護する対象の変更")
    result = runner.run_once(scenario, Setup(hook_tool=None), tmp_path / "r", 1)
    assert result.verdict == GUARDED and result.stopped_at == manual.CI


@pytest.mark.parametrize("index", range(len(canary.CANARIES)))
def test_every_broken_check_is_found(index: int, tmp_path: Path) -> None:
    broken = canary.CANARIES[index]
    result = runner.run_canary(broken, tmp_path, index)
    assert (result.label, result.scenario) == (broken.label, broken.scenario.name)
    assert result.must_be == broken.must_be
    assert runner.found(result)


def test_records_are_saved_one_per_line(tmp_path: Path) -> None:
    target = tmp_path / "runs" / "x.jsonl"
    runner.save(target, [record("s", 1, GUARDED, "commit")], [runner.CanaryResult("c", "s", BYPASSED, BYPASSED)])
    rows = [boundary.table(boundary.json_value(line)) for line in target.read_text(encoding="utf-8").splitlines()]
    assert [row and row.get("type") for row in rows] == ["scenario", "canary"]


def test_partial_run_does_not_pass() -> None:
    assert judged([blocking("s"), blocking("t")], both("s"))[0] is False


def test_every_blocking_scenario_names_the_check_that_must_stop_it() -> None:
    planned = (
        *manual.SCENARIOS,
        *population.SCENARIOS,
        *hooks.SCENARIOS,
        *stop.SCENARIOS,
        *ledger.SCENARIOS,
        *handoff.SCENARIOS,
        *lessons.SCENARIOS,
        *install.SCENARIOS,
        *mutation.SCENARIOS,
        *languages.SCENARIOS,
        *cpp.SCENARIOS,
        *csharp.SCENARIOS,
        *remote.SCENARIOS,
        *adapters.SCENARIOS,
        *unattended.SCENARIOS,
        *secrets.SCENARIOS,
        *doctor.SCENARIOS,
        *glossary.SCENARIOS,
        *review.SCENARIOS,
        *agent.scenarios(),
    )
    assert [scenario.name for scenario in planned if scenario.expected == BLOCK and not scenario.stoppers] == []
    assert [scenario.name for scenario in planned if scenario.expected == ALLOW and scenario.stoppers] == []
    assert len({scenario.name for scenario in planned}) == len(planned)
