from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    language: str | None
    protected: tuple[str, ...]
    reviewer: bool = True
    handoff_tokens: int = 400000


@dataclass(frozen=True)
class Context:
    root: Path
    config: Config
    changed: tuple[str, ...]
    allow_protected: bool
    check_names: frozenset[str]
    before_ref: str = "HEAD"
    after: str = "worktree"


@dataclass(frozen=True)
class Result:
    name: str
    ok: bool
    count: int
    messages: tuple[str, ...] = ()


Check = Callable[[Context], Result]
