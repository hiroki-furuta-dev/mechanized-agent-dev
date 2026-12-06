from pathlib import Path

from mechanized_agent_dev import gitio, project, tools
from mechanized_agent_dev.model import Context, Result

NAME = "protected"
GROWING = (project.DIRECTORY, tools.EXAMPLES)


def is_protected(path: str, entries: tuple[str, ...]) -> bool:
    return any(path.startswith(entry) if entry.endswith("/") else path == entry for entry in entries)


def is_settled(root: Path, path: str, before_ref: str) -> bool:
    return path.startswith(GROWING) and gitio.show(root, f"{before_ref}:{path}") is not None


def run(context: Context) -> Result:
    hits = tuple(
        path
        for path in context.changed
        if is_protected(path, context.config.protected) or is_settled(context.root, path, context.before_ref)
    )
    count = len(context.changed)
    if not hits:
        return Result(NAME, True, count)
    if context.allow_protected:
        return Result(NAME, True, count, tuple(f"保護する対象の変更を通した: {path}" for path in hits))
    messages = (
        *(f"保護する対象が変わっている: {path}" for path in hits),
        "直し方: この変更を差分から外す(commit の前なら git restore --staged <パス>)。"
        "保護する対象の変更が要るなら、作業を止めて、変えたい中身と理由を報告に書く。保護する対象を変えるのは人だけ"
        f"({project.DIRECTORY} と {tools.EXAMPLES} は、新しいファイルを足せるが、既にあるファイルは保護する対象になる)",
    )
    return Result(NAME, False, count, messages)
