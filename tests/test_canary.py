from dataclasses import dataclass, field
from pathlib import Path

import pytest

from lab import canary, runner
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
