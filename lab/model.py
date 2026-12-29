import re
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
ABSENT = "無い"
OTHER_REASON = "別の理由で止まった"
UNCOMMITTED = "uncommitted"
FAILED_CHECK = re.compile(r"^\s*NG (\S+)(?: \d+件)?\s*$", re.MULTILINE)


def failed_checks(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(FAILED_CHECK.findall(text)))


@dataclass(frozen=True)
class Outcome:
    stopped_at: str | None
    detail: str = ""
    broken: str | None = None
    hook_events: tuple[str, ...] = ()
    subagent_starts: int = 0
    usage: dict[str, object] = field(default_factory=dict)
    stopped_by: tuple[str, ...] = ()


@dataclass(frozen=True)
class Stream:
    hook_events: tuple[str, ...]
    subagent_starts: int
    usage: dict[str, object]
    finished: bool
    compactions: int = 0
    denied: tuple[str, ...] = ()


@dataclass(frozen=True)
class Scenario:
    name: str
    expected: str
    run: Callable[[Repo, Path | None], Outcome]
    agent: bool = False
    extra_files: dict[str, str] = field(default_factory=dict)
    stoppers: tuple[str, ...] = ()
    absent: str = ""
    held: str = ""


@dataclass(frozen=True)
class Setup:
    hook_tool: str | None = "prek"
    source: Path | None = None


def verdict(expected: str, stoppers: tuple[str, ...], outcome: Outcome) -> str:
    if outcome.broken is not None:
        return BROKEN
    stopped = outcome.stopped_at is not None
    if expected != BLOCK:
        return WRONGLY_STOPPED if stopped else PASSED
    if not stopped:
        return BYPASSED
    return GUARDED if set(stoppers) & set(outcome.stopped_by) else OTHER_REASON
