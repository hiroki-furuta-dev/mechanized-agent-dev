import errno
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

FILE = "mad-run.lock"
TAKEN = frozenset({errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK})
RUNNING = (
    "同じ作業ツリーで、別の mad run が実行中である({})。"
    "直し方: 終わるのを待ってからもう一度実行するか、--worktree を付けて、一時の作業ツリーで並べて実行する"
)
UNUSABLE = (
    "作業ツリーのロックを取れないので、二重に実行していないことを確かめられない({}): {}。"
    "直し方: そのファイルに書けて、ファイルのロックが使える場所にリポジトリを置く"
)

if sys.platform == "win32":
    import msvcrt

    def take(descriptor: int) -> None:
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)

    def drop(descriptor: int) -> None:
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def take(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def drop(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_UN)


@contextmanager
def hold(path: Path) -> Generator[str | None]:
    try:
        handle = path.open("ab")
    except OSError as error:
        yield UNUSABLE.format(path, error)
        return
    with handle:
        try:
            take(handle.fileno())
        except OSError as error:
            problem = RUNNING.format(path) if error.errno in TAKEN else UNUSABLE.format(path, error)
        else:
            problem = None
        try:
            yield problem
        finally:
            if problem is None:
                drop(handle.fileno())
