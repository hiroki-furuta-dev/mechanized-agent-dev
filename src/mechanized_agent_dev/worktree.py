import shutil
import tempfile
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import gitio

PREFIX = "mad-run-"
BRANCHES = "refs/heads/"


@dataclass(frozen=True)
class Place:
    root: Path
    holder: Path
    tree: Path
    branch: str
    start: str


@dataclass(frozen=True)
class Left:
    branch: str
    trouble: str = ""


def branch_name() -> str:
    return f"mad-run/{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"


def create(root: Path, start: str, branch: str | None) -> Place:
    name = branch_name() if branch is None else branch
    gitio.add_branch(root, name, start)
    holder = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
    place = Place(root, holder, holder / root.name, name, start)
    try:
        gitio.add_worktree(root, place.tree, name)
    except BaseException:
        remove(place)
        raise
    return place


def remove(place: Place) -> Left:
    shutil.rmtree(place.holder, ignore_errors=True)
    ref = f"{BRANCHES}{place.branch}"
    trouble = f"残った場所: {place.holder}" if place.holder.exists() else ""
    try:
        if gitio.commit_of(place.root, ref) == place.start:
            gitio.drop_ref(place.root, ref, place.start)
        gitio.remove_worktree(place.root, place.tree)
    except gitio.GitError as error:
        trouble = f"{trouble} {error}".strip()
    return Left(place.branch if gitio.has_ref(place.root, ref) else "", trouble)


def moved(root: Path, tree: Path, paths: Sequence[str]) -> tuple[str, ...]:
    inside = [Path(path).relative_to(root) for path in paths if path and Path(path).is_relative_to(root)]
    return tuple(str(tree / relative) for relative in inside if (tree / relative).is_dir())
