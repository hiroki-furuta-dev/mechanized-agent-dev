import io
import math
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import gitio, scope
from mechanized_agent_dev.model import Context

HEAD = 40
EXAMPLES = "ledger/examples/"
PYTEST_CONFIG = "pyproject.toml"
PYTEST_VARIABLES = "PYTEST_"
REPOSITORY_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_CONFIG",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
        "GIT_DIR",
        "GIT_GRAFT_FILE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_REPLACE_REF_BASE",
        "GIT_SHALLOW_FILE",
        "GIT_WORK_TREE",
    }
)
SOURCE_DIRECTORY = "src"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
NODE = re.compile(r"^(\S+?::\S.*)$", re.MULTILINE)
COLLECTED_CODES = (0, 5)
GRACE = 30
MEMORY_VARIABLE = "MAD_TEST_MEMORY_MB"
MEMORY_SHARE = 0.5
MEMORY_CODE = 137
MEGABYTE = 1024 * 1024
DEFAULT_PAGE = 4096
PROCESSES = Path("/proc")
POLL = 0.5
OVER_MEMORY = (
    "\nテストの実行が使うメモリが上限({} MB)を超えたので、止めた。"
    "直し方: 止まらないループや、際限なく増える一覧が無いかを確かめる。テストが本当にこの量を使うなら、"
    "環境変数 MAD_TEST_MEMORY_MB に上限(MB)を書いて実行する(既定は機械のメモリの半分)"
)
UNWATCHED = (
    "この機械には /proc が無いので、テストの実行が使うメモリを見張っていない"
    "(上限を超えても止まらない。環境変数 MAD_TEST_MEMORY_MB も働かない)。時間の上限は働く"
)


def system_value(name: str) -> int | None:
    try:
        return os.sysconf(name)
    except (AttributeError, ValueError, OSError):
        return None


PAGE = system_value("SC_PAGE_SIZE") or DEFAULT_PAGE


class OutOfTimeError(Exception):
    pass


@dataclass
class Allowance:
    ends: float | None = None

    def left(self) -> float | None:
        return None if self.ends is None else self.ends - time.monotonic()


ALLOWANCE = Allowance()


@contextmanager
def within(seconds: float) -> Generator[None]:
    before = ALLOWANCE.ends
    ALLOWANCE.ends = time.monotonic() + seconds
    try:
        yield
    finally:
        ALLOWANCE.ends = before


def files(root: Path, *patterns: str) -> tuple[str, ...]:
    proc = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *patterns],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise gitio.GitError(
            f"git ls-files が失敗した: {proc.stderr.strip()}。"
            "直し方: 上の git の文を読み、リポジトリの状態を直してから、もう一度実行する"
        )
    return tuple(
        name for name in proc.stdout.split("\0") if name and not name.startswith(EXAMPLES) and (root / name).is_file()
    )


def owned(context: Context, *patterns: str) -> tuple[str, ...]:
    found = files(context.root, *patterns)
    return found if context.language is None else scope.owned(context.config, context.language, found)


def output(root: Path, name: str, *args: str) -> tuple[int, str]:
    proc = guarded([sys.executable, "-P", "-m", name, *args], root, dict(os.environ), None, None)
    return proc.returncode, proc.stdout + proc.stderr


def head(lines: list[str]) -> tuple[str, ...]:
    if len(lines) > HEAD + 1:
        return (*lines[:HEAD], f"(途中の {len(lines) - HEAD - 1} 行を省いた)", lines[-1])
    return tuple(lines)


def module(root: Path, name: str, *args: str) -> tuple[int, tuple[str, ...]]:
    code, text = output(root, name, *args)
    return code, head(text.strip().splitlines())


def deadline(timeout: float | None) -> Callable[[], None] | None:
    if timeout is None or not hasattr(signal, "alarm"):
        return None

    def arm() -> None:
        signal.alarm(math.ceil(timeout) + GRACE)

    return arm


def memory_limit() -> int | None:
    asked = os.environ.get(MEMORY_VARIABLE, "")
    if asked.isdigit() and int(asked) > 0:
        return int(asked) * MEGABYTE
    pages, size = system_value("SC_PHYS_PAGES"), system_value("SC_PAGE_SIZE")
    return None if pages is None or size is None else int(pages * size * MEMORY_SHARE)


def watches_memory(table: Path) -> bool:
    return (table / "self" / "statm").is_file()


def gaps() -> tuple[str, ...]:
    return () if watches_memory(PROCESSES) else (UNWATCHED,)


def session_memory(session: int, table: Path) -> int:
    pages = 0
    for entry in table.glob("[0-9]*"):
        try:
            fields = (entry / "stat").read_text(encoding="utf-8").rpartition(")")[2].split()
            if int(fields[3]) == session:
                pages += int((entry / "statm").read_text(encoding="utf-8").split()[1])
        except (OSError, ValueError, IndexError):
            continue
    return pages * PAGE


def stop_tree(process: int) -> bool:
    command = ["taskkill", "/T", "/F", "/PID", str(process)]
    try:
        return subprocess.run(command, capture_output=True, check=False).returncode == 0
    except OSError:
        return False


def stop_session(session: int) -> bool:
    if not hasattr(os, "killpg"):
        return stop_tree(session)
    try:
        os.killpg(session, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def watch(session: int, limit: int, done: threading.Event, over: threading.Event, table: Path) -> None:
    while not done.wait(POLL):
        if session_memory(session, table) > limit:
            over.set()
            stop_session(session)
            return


def guarded(
    arguments: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout: float | None,
    limit: int | None,
    given: str | None = None,
) -> subprocess.CompletedProcess[str]:
    left = ALLOWANCE.left()
    if left is not None and left <= 0:
        raise OutOfTimeError(arguments[0])
    shortened = left is not None and (timeout is None or left < timeout)
    allowed = left if shortened else timeout
    if not watches_memory(PROCESSES):
        limit = None
    process = subprocess.Popen(
        arguments,
        cwd=cwd,
        env=env,
        stdin=None if given is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=True,
        preexec_fn=deadline(allowed if given is None else None),
    )
    done, over = threading.Event(), threading.Event()
    watcher = threading.Thread(target=watch, args=(process.pid, limit or 0, done, over, PROCESSES), daemon=True)
    if limit is not None:
        watcher.start()
    try:
        out, err = process.communicate(given, timeout=allowed)
    except BaseException as error:
        stop_session(process.pid)
        process.communicate()
        if shortened and isinstance(error, subprocess.TimeoutExpired):
            raise OutOfTimeError(arguments[0]) from error
        raise
    finally:
        done.set()
        if limit is not None:
            watcher.join(timeout=POLL * 4)
    if over.is_set() and limit is not None:
        return subprocess.CompletedProcess(arguments, MEMORY_CODE, out, err + OVER_MEMORY.format(limit // MEGABYTE))
    return subprocess.CompletedProcess(arguments, process.returncode, out, err)


def watched(
    arguments: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: float | None = None
) -> tuple[int, str]:
    proc = guarded(arguments, cwd, dict(os.environ) if env is None else env, timeout, memory_limit())
    return proc.returncode, proc.stdout + proc.stderr


def pytest(
    root: Path, *args: str, source: Path | None = None, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith(PYTEST_VARIABLES)}
    env = {key: value for key, value in env.items() if key not in REPOSITORY_VARIABLES}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if source is not None and source.is_dir():
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(source), env.get("PYTHONPATH"))))
    command = [sys.executable, "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", PYTEST_CONFIG, *args]
    return guarded(command, root, env, timeout, memory_limit())


def shortfall(name: str, wanted: int, counted: int | None) -> str | None:
    if counted is None:
        return (
            f"{name} の出力から、検査したファイルの数を読めなかった。"
            "直し方: uv sync を実行して道具を入れ直し、もう一度 uv run mad check を実行する"
        )
    if counted < wanted:
        return (
            f"{name} が検査したファイルは {counted} 件で、渡した {wanted} 件より少ない。"
            "直し方: 上の出力を読み、検査されなかったファイルを直す"
        )
    return None


@contextmanager
def extracted(root: Path, ref: str) -> Generator[Path | None]:
    data = gitio.archive(root, ref)
    if data is None:
        yield None
        return
    with tempfile.TemporaryDirectory() as directory:
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                tar.extractall(directory, filter="data")
        except tarfile.TarError:
            yield None
            return
        yield Path(directory)


def collect(directory: Path, own_source: bool) -> set[str] | None:
    source = directory / SOURCE_DIRECTORY if own_source else None
    proc = pytest(directory, "--collect-only", source=source)
    if proc.returncode not in COLLECTED_CODES:
        return None
    return set(NODE.findall(proc.stdout))
