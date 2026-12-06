import os
import subprocess
import sys
from pathlib import Path

HEAD = 40
EXAMPLES = "ledger/examples/"
PYTEST_CONFIG = "pyproject.toml"
PYTEST_VARIABLES = "PYTEST_"
SOURCE_DIRECTORY = "src"


def files(root: Path, *patterns: str) -> tuple[str, ...]:
    proc = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *patterns],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return tuple(
        name for name in proc.stdout.split("\0") if name and not name.startswith(EXAMPLES) and (root / name).is_file()
    )


def python_files(root: Path) -> tuple[str, ...]:
    return files(root, "*.py")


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


def pytest(root: Path, *args: str, source: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith(PYTEST_VARIABLES)}
    if source is not None and source.is_dir():
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(source), env.get("PYTHONPATH"))))
    return subprocess.run(
        [sys.executable, "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", PYTEST_CONFIG, *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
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
