import subprocess
import sys
from pathlib import Path

from mechanized_agent_dev import tools
from mechanized_agent_dev.model import Check, Context, Result

DIRECTORY = "checks/"
HEAD = 20
FIX = (
    "直し方: 上の文に従って、示されたファイルを直す。この検査は、台帳に記録した誤りの再発を止めるために足したもので、"
    "検査の側は変えない"
)


def scripts(root: Path) -> dict[str, str]:
    folder = root / DIRECTORY
    if not folder.is_dir():
        return {}
    return {
        path.stem.replace("_", "-"): f"{DIRECTORY}{path.name}"
        for path in sorted(folder.glob("*.py"))
        if not path.stem.startswith("_")
    }


def execute(root: Path, script: str, files: tuple[str, ...]) -> tuple[int, tuple[str, ...]]:
    proc = subprocess.run([sys.executable, script, *files], cwd=root, capture_output=True, text=True, check=False)
    lines = (proc.stdout + proc.stderr).strip().splitlines()
    if len(lines) > HEAD:
        lines = [*lines[:HEAD], f"(残りの {len(lines) - HEAD} 行を省いた)"]
    return proc.returncode, tuple(lines)


def check(name: str, script: str) -> Check:
    def run(context: Context) -> Result:
        files = tools.files(context.root)
        code, lines = execute(context.root, script, files)
        if code == 0:
            return Result(name, True, len(files))
        return Result(name, False, len(files), (*lines, FIX))

    return run
