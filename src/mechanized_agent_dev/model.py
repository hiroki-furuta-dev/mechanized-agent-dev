from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Remote:
    name: str
    inputs: tuple[str, ...]
    result: str


@dataclass(frozen=True)
class Config:
    language: str | None
    protected: tuple[str, ...]
    reviewer: bool = True
    handoff_tokens: int = 400000
    languages: tuple[tuple[str, str], ...] = ()
    unchecked: tuple[str, ...] = ()
    remote: tuple[Remote, ...] = ()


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
