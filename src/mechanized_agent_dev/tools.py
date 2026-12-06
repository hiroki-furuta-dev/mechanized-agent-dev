import subprocess
import sys
from pathlib import Path

HEAD = 40


def python_files(root: Path) -> tuple[str, ...]:
    proc = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.py"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return tuple(name for name in proc.stdout.split("\0") if name and (root / name).is_file())


def module(root: Path, name: str, *args: str) -> tuple[int, tuple[str, ...]]:
    proc = subprocess.run([sys.executable, "-m", name, *args], cwd=root, capture_output=True, text=True, check=False)
    lines = (proc.stdout + proc.stderr).strip().splitlines()
    if len(lines) > HEAD + 1:
        lines = [*lines[:HEAD], f"(途中の {len(lines) - HEAD - 1} 行を省いた)", lines[-1]]
    return proc.returncode, tuple(lines)
