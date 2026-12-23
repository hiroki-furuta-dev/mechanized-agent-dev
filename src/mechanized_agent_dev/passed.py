import hashlib
import sys
from functools import cache
from pathlib import Path

from mechanized_agent_dev import gitio

RECORD_FILE = "mad-passed-checks"
KEPT = 50


@cache
def version() -> str:
    folder = Path(__file__).parent
    digest = hashlib.sha256(sys.version.encode("utf-8"))
    for path in sorted(folder.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(f"\0{path.relative_to(folder).as_posix()}\0".encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def content(root: Path, name: str) -> str:
    path = root / name
    if path.is_symlink():
        return f"link {path.readlink()}"
    if not path.is_file():
        return "gone"
    return f"{path.stat().st_mode & 0o111:o} {hashlib.sha256(path.read_bytes()).hexdigest()}"


def key(root: Path, before: str) -> str:
    ends = (version(), gitio.commit_of(root, before), gitio.commit_of(root, "HEAD"))
    digest = hashlib.sha256("\0".join(ends).encode())
    for name in gitio.all_files(root):
        digest.update(f"\0{name}\0{content(root, name)}".encode())
    return digest.hexdigest()


def recorded(root: Path) -> list[str]:
    path = Path(gitio.git_dir(root)) / RECORD_FILE
    return path.read_text(encoding="utf-8").split() if path.is_file() else []


def remember(root: Path, found: str) -> None:
    kept = [*(entry for entry in recorded(root) if entry != found), found][-KEPT:]
    (Path(gitio.git_dir(root)) / RECORD_FILE).write_text("\n".join(kept) + "\n", encoding="utf-8")
