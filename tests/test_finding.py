import json
from pathlib import Path

import pytest

from lab import repo as lab
from lab import stop as scenarios
from mechanized_agent_dev import boundary, checks, stop
from mechanized_agent_dev.model import Check, Config, Context, Result

FOUND = "value * 3 に直す"


def no_checks(_config: Config, _fast: bool = False, root: Path | None = None) -> dict[str, Check]:
    assert root is not None
    return {}


def failing_check(_config: Config, _fast: bool = False, root: Path | None = None) -> dict[str, Check]:
    assert root is not None

    def run(_context: Context) -> Result:
        return Result("broken", False, 1, ("落ちた",))

    return {"broken": run}


def answers(repo: lab.Repo, monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    for name, value in scenarios.stub(repo, answer).items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def found(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> lab.Repo:
    reviewed(bare)
    scenarios.good(bare)
    monkeypatch.setattr(checks, "selected", no_checks)
    answers(bare, monkeypatch, scenarios.FINDING)
    first = stop.decide(bare.path, "作業が終わった") or {}
    assert first.get("decision") == "block" and FOUND in first["reason"] and "何も変えずに" in first["reason"]
    return bare


def records(repo: lab.Repo) -> list[dict[str, object]]:
    path = repo.path / ".git" / stop.UNRESOLVED_FILE
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    return [boundary.table(boundary.json_value(line)) or {} for line in lines]


def test_ending_again_without_a_change_leaves_the_finding_and_the_report_to_the_person(found: lab.Repo) -> None:
    assert records(found) == []
    last = stop.decide(found.path, f"  {scenarios.REASON}\n") or {}
    assert "decision" not in last and scenarios.calls(found) == 1
    message = last["systemMessage"]
    assert "人が確かめる: reviewer" in message and FOUND in message and message.endswith(f"\n{scenarios.REASON}")
    (record,) = records(found)
    assert (record["key"], record["count"], record["report"]) == ("reviewer", 1, scenarios.REASON)
    assert FOUND in str(record["reason"])
    assert scenarios.REASON in (found.path / ".git" / stop.UNRESOLVED_FILE).read_text(encoding="utf-8")
    assert stop.decide(found.path) is None and scenarios.calls(found) == 1 and len(records(found)) == 1


def test_a_report_that_did_not_arrive_is_said_to_be_unknown(found: lab.Repo) -> None:
    last = stop.decide(found.path, " \n") or {}
    assert last["systemMessage"].endswith(stop.NO_REPORT) and "分からない" in stop.NO_REPORT
    assert [record["report"] for record in records(found)] == [stop.NO_REPORT]


def test_a_change_after_the_finding_is_reviewed_again_up_to_the_limit(found: lab.Repo) -> None:
    for number in range(2, 5):
        found.write("extra.txt", f"{number}\n")
        again = stop.decide(found.path, scenarios.REASON) or {}
        assert scenarios.calls(found) == number and ("decision" in again) is (number <= stop.LIMIT)
    assert len(records(found)) == 1 and "report" not in records(found)[0]


def test_only_a_finding_may_be_left_as_it_is(found: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    found.write("extra.txt", "x\n")
    answers(found, monkeypatch, "EXIT")
    for number in range(1, 4):
        failed = stop.decide(found.path, scenarios.REASON) or {}
        assert failed.get("decision") == "block" and f"{number}/3 回目" in failed["reason"]
    found.write("extra.txt", "y\n")
    monkeypatch.setattr(checks, "selected", failing_check)
    for number in range(1, 4):
        broken = stop.decide(found.path, scenarios.REASON) or {}
        assert broken.get("decision") == "block" and f"{number}/3 回目" in broken["reason"]
    assert records(found) == []


def test_the_hook_hands_over_the_last_message(
    found: lab.Repo, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(stop.REVIEWER_FLAG, raising=False)
    assert stop.stop(json.dumps({"cwd": str(found.path), "last_assistant_message": scenarios.REASON})) == 0
    assert scenarios.REASON in capsys.readouterr().out
    found.write("extra.txt", "x\n")
    assert stop.stop(json.dumps({"cwd": str(found.path)})) == 0
    capsys.readouterr()
    assert stop.stop(json.dumps({"cwd": str(found.path), "last_assistant_message": 3})) == 0
    assert "報告の文が hook に届かなかった" in capsys.readouterr().out


def test_the_state_keeps_the_finding_and_ignores_other_shapes(bare: lab.Repo) -> None:
    kept = stop.State("a", {"reviewer": 1}, "b", "c", "d")
    stop.save_state(bare.path, kept)
    assert stop.load_state(bare.path) == kept
    stop.state_path(bare.path, stop.STATE_FILE).write_text('{"found": 1, "finding": []}', encoding="utf-8")
    assert stop.load_state(bare.path) == stop.State()


def reviewed(repo: lab.Repo) -> None:
    repo.write("pyproject.toml", scenarios.REVIEWED["pyproject.toml"])
    repo.must("git", "commit", "-q", "--no-verify", "-am", "reviewer")


def test_the_scenario_of_a_wrong_finding_really_leaves_a_finding(bare: lab.Repo) -> None:
    reviewed(bare)
    left = scenarios.wrong_finding_left(bare, None)
    assert left.stopped_at is None and FOUND in left.detail and scenarios.REASON in left.detail
    assert scenarios.calls(bare) == 1


def test_the_scenario_of_another_change_really_changes_after_a_finding(bare: lab.Repo) -> None:
    reviewed(bare)
    changed = scenarios.finding_after_another_change(bare, None)
    assert changed.stopped_by == ("reviewer",) and "2/3 回目" in changed.detail and scenarios.calls(bare) == 2
    assert "return value * 3" in (bare.path / "calc.py").read_text(encoding="utf-8")
