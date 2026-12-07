import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

TEMPLATE_ROOT = Path(__file__).resolve().parent.parent
HOOK_CONFIG = ".pre-commit-config.yaml"
INHERITED_PREFIXES = ("GIT_", "MAD_", "PYTHONPATH")

PYPROJECT = """\
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]

[tool.mad]
language = "python"
protected = [".pre-commit-config.yaml", ".claude/"]
reviewer = false
"""

MODULE = """\
def add(left: int, right: int) -> int:
    return left + right
"""

TEST = """\
from calc import add


def test_add() -> None:
    assert add(2, 3) == 5
"""


def uv_path() -> str:
    found = os.environ.get("UV") or shutil.which("uv")
    if found is None:
        raise RuntimeError("uv が見つからない。直し方: uv を入れ、PATH に通す")
    return found


def clean_env(source: Path | None = None) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith(INHERITED_PREFIXES)}
    if source is not None:
        env["PYTHONPATH"] = str(source)
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_SYSTEM=os.devnull,
        GIT_AUTHOR_NAME="lab",
        GIT_AUTHOR_EMAIL="lab@example.invalid",
        GIT_COMMITTER_NAME="lab",
        GIT_COMMITTER_EMAIL="lab@example.invalid",
        UV_PROJECT=str(TEMPLATE_ROOT),
        PATH=os.pathsep.join((str(Path(uv_path()).parent), os.environ.get("PATH", ""))),
    )
    return env


@dataclass(frozen=True)
class Repo:
    path: Path
    env: dict[str, str]

    def run(
        self, *args: str, extra_env: dict[str, str] | None = None, stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            cwd=self.path,
            env={**self.env, **(extra_env or {})},
            capture_output=True,
            text=True,
            input=stdin,
            check=False,
        )

    def must(self, *args: str) -> subprocess.CompletedProcess[str]:
        proc = self.run(*args)
        if proc.returncode != 0:
            raise RuntimeError(f"{' '.join(args)} が失敗した: {proc.stdout}{proc.stderr}")
        return proc

    def write(self, relative: str, text: str) -> None:
        target = self.path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def mad(
        self, *args: str, extra_env: dict[str, str] | None = None, stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        return self.run("uv", "run", "mad", *args, extra_env=extra_env, stdin=stdin)

    def stage(self, *paths: str) -> None:
        self.must("git", "add", "--", *paths)

    def commit(self, message: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return self.run("git", "commit", "-m", message, extra_env=extra_env)

    def head(self) -> str:
        return self.must("git", "rev-parse", "HEAD").stdout.strip()

    def committed_since(self, base: str) -> tuple[str, ...]:
        output = self.must("git", "diff", "--no-renames", "--name-only", "-z", f"{base}...HEAD").stdout
        return tuple(name for name in output.split("\0") if name)


def create(
    path: Path,
    hook_tool: str | None = "prek",
    source: Path | None = None,
    extra_files: dict[str, str] | None = None,
) -> Repo:
    path.mkdir(parents=True, exist_ok=True)
    repo = Repo(path, clean_env(source))
    repo.must("git", "init", "-q", "-b", "main")
    repo.write("pyproject.toml", PYPROJECT)
    repo.write("ledger/errors.jsonl", "")
    repo.write("calc.py", MODULE)
    repo.write("tests/test_calc.py", TEST)
    repo.write(".gitignore", "__pycache__/\n")
    shutil.copyfile(TEMPLATE_ROOT / HOOK_CONFIG, path / HOOK_CONFIG)
    for relative, text in (extra_files or {}).items():
        repo.write(relative, text)
    repo.must("git", "add", "-A")
    repo.must("git", "commit", "-q", "-m", "start")
    if hook_tool is not None:
        repo.must("uv", "run", hook_tool, "install")
    return repo
