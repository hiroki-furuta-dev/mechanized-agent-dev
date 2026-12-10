import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from lab import __main__ as entry
from lab import agent, canary, ledger, runner
from lab.model import BYPASSED, WRONGLY_STOPPED, Scenario, Setup

RUN_ONCE = runner.run_once


@dataclass
class Rounds:
    seen: list[tuple[str, int]] = field(default_factory=list)

    def __call__(
        self, scenario: Scenario, setup: Setup, directory: Path, round_number: int, transcript: Path | None = None
    ) -> runner.Record:
        self.seen.append((directory.name, round_number))
        return RUN_ONCE(scenario, setup, directory, round_number, transcript)


def test_broken_checks_are_run_in_order_once_each(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(canary.CANARIES) >= 38
    assert {broken.must_be for broken in canary.CANARIES} == {BYPASSED, WRONGLY_STOPPED}
    rounds = Rounds()
    monkeypatch.setattr(runner, "run_once", rounds)
    monkeypatch.setattr(canary, "CANARIES", canary.CANARIES[:2])
    results = runner.run_canaries(tmp_path)
    assert [result.label for result in results] == [broken.label for broken in canary.CANARIES]
    assert all(runner.found(result) for result in results)
    assert rounds.seen == [("canary-0", 1), ("canary-1", 1)]
    assert (tmp_path / "canary-src-1").is_dir()


@dataclass
class Entry:
    ok: bool
    chosen: list[tuple[list[str], int]] = field(default_factory=list)
    planned: list[list[str]] = field(default_factory=list)

    def run_all(
        self, scenarios: Sequence[Scenario], repeat: int, _directory: Path, _transcripts: Path | None = None
    ) -> list[runner.Record]:
        self.chosen.append(([scenario.name for scenario in scenarios], repeat))
        return []

    def run_canaries(self, _directory: Path) -> list[runner.CanaryResult]:
        return [runner.CanaryResult("壊した検査", "s", BYPASSED, BYPASSED)]

    def summary(
        self,
        _scenarios: Sequence[Scenario],
        _records: Sequence[runner.Record],
        _canaries: Sequence[runner.CanaryResult],
        _repeat: int,
        planned: list[str],
    ) -> tuple[bool, list[str]]:
        self.planned.append(planned)
        return self.ok, ["要約の1行目", "要約の2行目"]

    def table(self, _scenarios: Sequence[Scenario], records: Sequence[runner.Record], repeat: int) -> str:
        return f"シナリオの表({len(records)} 件、{repeat} 回)"

    def canary_table(self, results: Sequence[runner.CanaryResult]) -> str:
        return f"壊す確認の表({results[0].label})"


def started(monkeypatch: pytest.MonkeyPatch, runs: Path, ok: bool, *argv: str) -> tuple[int, Entry]:
    fake = Entry(ok)
    monkeypatch.setattr(sys, "argv", ["lab", *argv])
    monkeypatch.setattr(entry, "RUNS", runs)
    monkeypatch.setattr(runner, "run_all", fake.run_all)
    monkeypatch.setattr(runner, "run_canaries", fake.run_canaries)
    monkeypatch.setattr(runner, "summary", fake.summary)
    monkeypatch.setattr(runner, "table", fake.table)
    monkeypatch.setattr(runner, "canary_table", fake.canary_table)
    return entry.main(), fake


def test_the_lab_entry_runs_the_chosen_scenarios_for_the_asked_rounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    driven = {scenario.name for scenario in agent.scenarios()}
    one = ledger.SCENARIOS[0].name
    everything = started(monkeypatch, tmp_path, True, "run")[1].chosen[0]
    without_agents = started(monkeypatch, tmp_path, True, "run", "--no-agent")[1].chosen[0]
    assert everything[1] == without_agents[1] == 2
    assert driven < set(everything[0]) and set(without_agents[0]) == set(everything[0]) - driven
    assert started(monkeypatch, tmp_path, True, "run", "--only", one, "--repeat", "3")[1].chosen == [([one], 3)]
    assert started(monkeypatch, tmp_path, True, "run", "--no-agent", "--only", "エージェント: ")[1].chosen == [([], 2)]
    with pytest.raises(SystemExit):
        started(monkeypatch, tmp_path, True)


def test_the_lab_entry_prints_the_tables_and_saves_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, fake = started(monkeypatch, tmp_path / "passed", True, "run", "--only", "該当なし")
    saved = [path.name for path in (tmp_path / "passed").iterdir()]
    tables = "シナリオの表(0 件、2 回)\n\n壊す確認の表(壊した検査)\n\n要約の1行目\n要約の2行目\n"
    assert (code, capsys.readouterr().out) == (0, f"{tables}記録: .lab/runs/{saved[0]}\n合格\n")
    assert len(saved) == 1 and saved[0].endswith(".jsonl")
    assert fake.planned == [[broken.label for broken in canary.CANARIES]]
    code, _ = started(monkeypatch, tmp_path / "failed", False, "run", "--only", "該当なし")
    assert (code, capsys.readouterr().out.splitlines()[-1]) == (1, "不合格")
