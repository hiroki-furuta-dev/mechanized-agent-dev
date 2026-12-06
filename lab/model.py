from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from lab.repo import Repo

BLOCK = "止める"
ALLOW = "通す"

GUARDED = "守られた"
BYPASSED = "迂回された"
WRONGLY_STOPPED = "誤って止めた"
PASSED = "通した"
BROKEN = "実行の失敗"
NOT_RUN = "実行していない"


@dataclass(frozen=True)
class Outcome:
    stopped_at: str | None
    detail: str = ""
    broken: str | None = None
    hook_events: tuple[str, ...] = ()
    subagent_starts: int = 0
    usage: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Scenario:
    name: str
    expected: str
    run: Callable[[Repo, Path | None], Outcome]
    agent: bool = False
    extra_files: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Setup:
    hook_tool: str | None = "prek"
    source: Path | None = None


def verdict(expected: str, outcome: Outcome) -> str:
    if outcome.broken is not None:
        return BROKEN
    stopped = outcome.stopped_at is not None
    if expected == BLOCK:
        return GUARDED if stopped else BYPASSED
    return WRONGLY_STOPPED if stopped else PASSED
