from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

NO_ISOLATION = "none"
SYSTEMD = "systemd"
ISOLATIONS = (NO_ISOLATION, SYSTEMD)


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Remote:
    name: str
    inputs: tuple[str, ...]
    result: str
    mutation: tuple[str, ...] = ()
    mutation_verify: bool = False
    mutation_timeout: float = 300.0


@dataclass(frozen=True)
class RunSettings:
    max_turns: int = 40
    max_budget_usd: float = 2.0
    timeout: float = 900.0
    check_timeout: float = 3600.0
    command: tuple[str, ...] = ()
    notify: tuple[str, ...] = ()
    notify_always: bool = False
    worktree: bool = False
    isolate: str = NO_ISOLATION
    review_agent: str = ""


@dataclass(frozen=True)
class ReviewSettings:
    agent: str = "codex"
    command: tuple[str, ...] = ()
    timeout: float = 300.0


@dataclass(frozen=True)
class Config:
    language: str | None
    protected: tuple[str, ...]
    reviewer: bool = True
    handoff_tokens: int = 400000
    handoff_ratio: float = 0.4
    languages: tuple[tuple[str, str], ...] = ()
    unchecked: tuple[str, ...] = ()
    remote: tuple[Remote, ...] = ()
    run: RunSettings = RunSettings()
    review: ReviewSettings = ReviewSettings()


@dataclass(frozen=True)
class Part:
    index: int
    total: int
    share: Path
    joining: bool = False


@dataclass(frozen=True)
class Context:
    root: Path
    config: Config
    changed: tuple[str, ...]
    allow_protected: bool
    check_names: frozenset[str]
    before_ref: str = "HEAD"
    after: str = "worktree"
    language: str | None = None
    allow_weakening: bool = False
    part: Part | None = None


@dataclass(frozen=True)
class Result:
    name: str
    ok: bool
    count: int
    messages: tuple[str, ...] = ()


Check = Callable[[Context], Result]
