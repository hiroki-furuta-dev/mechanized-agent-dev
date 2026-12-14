import io
import math
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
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
    proc = subprocess.run(
        [sys.executable, "-P", "-m", name, *args], cwd=root, capture_output=True, text=True, check=False
    )
    return proc.returncode, proc.stdout + proc.stderr


def head(lines: list[str]) -> tuple[str, ...]:
    if len(lines) > HEAD + 1:
        return (*lines[:HEAD], f"(途中の {len(lines) - HEAD - 1} 行を省いた)", lines[-1])
    return tuple(lines)


def module(root: Path, name: str, *args: str) -> tuple[int, tuple[str, ...]]:
    code, text = output(root, name, *args)
    return code, head(text.strip().splitlines())


def deadline(timeout: float | None) -> Callable[[], None] | None:
    if timeout is None:
        return None

    def arm() -> None:
        signal.alarm(math.ceil(timeout) + GRACE)

    return arm


def pytest(
    root: Path, *args: str, source: Path | None = None, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith(PYTEST_VARIABLES)}
    env = {key: value for key, value in env.items() if key not in REPOSITORY_VARIABLES}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if source is not None and source.is_dir():
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(source), env.get("PYTHONPATH"))))
    return subprocess.run(
        [sys.executable, "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", PYTEST_CONFIG, *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        preexec_fn=deadline(timeout),
    )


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
