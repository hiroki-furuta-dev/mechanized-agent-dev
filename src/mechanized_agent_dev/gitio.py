import subprocess
from pathlib import Path


class GitError(Exception):
    pass


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise GitError(
            f"git {' '.join(args)} が失敗した: {proc.stderr.strip()}。"
            "直し方: 上の git の文を読み、リポジトリの状態を直してから、もう一度実行する"
        )
    return proc.stdout


def root(cwd: Path) -> Path:
    try:
        return Path(_git(cwd, "rev-parse", "--show-toplevel").strip())
    except GitError as error:
        raise GitError(
            "git のリポジトリの中で実行していない。直し方: リポジトリのディレクトリへ移ってから実行する"
        ) from error


def show(repo: Path, spec: str) -> str | None:
    proc = subprocess.run(["git", "show", spec], cwd=repo, capture_output=True, text=True, check=False)
    return proc.stdout if proc.returncode == 0 else None


def changed_against(repo: Path, ref: str) -> tuple[str, ...]:
    tracked = _names(_git(repo, "diff", "--no-renames", "--name-only", "-z", ref))
    untracked = _names(_git(repo, "ls-files", "-z", "--others", "--exclude-standard"))
    return tuple(dict.fromkeys((*tracked, *untracked)))


def diff_text(repo: Path, ref: str) -> str:
    return _git(repo, "diff", "--no-renames", ref)


def has_ref(repo: Path, ref: str) -> bool:
    proc = subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=repo, capture_output=True, check=False)
    return proc.returncode == 0


def archive(repo: Path, ref: str) -> bytes | None:
    proc = subprocess.run(["git", "archive", "--format=tar", ref], cwd=repo, capture_output=True, check=False)
    return proc.stdout if proc.returncode == 0 else None


def tracked_at(repo: Path, ref: str, *prefixes: str) -> tuple[str, ...]:
    proc = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "-z", ref, "--", *prefixes],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return _names(proc.stdout) if proc.returncode == 0 else ()


def git_dir(repo: Path) -> str:
    return _git(repo, "rev-parse", "--absolute-git-dir").strip()


def merge_base(repo: Path, base: str) -> str:
    return _git(repo, "merge-base", base, "HEAD").strip()


def current_branch(repo: Path) -> str:
    return _git(repo, "branch", "--show-current").strip()


def _names(output: str) -> tuple[str, ...]:
    return tuple(name for name in output.split("\0") if name)


def changed_staged(repo: Path) -> tuple[str, ...]:
    return _names(_git(repo, "diff", "--cached", "--no-renames", "--name-only", "-z"))


def changed_since(repo: Path, base: str) -> tuple[str, ...]:
    try:
        return _names(_git(repo, "diff", "--no-renames", "--name-only", "-z", f"{base}...HEAD"))
    except GitError as error:
        raise GitError(
            f"{error}。直し方: --base に、取得済みのブランチかコミットを渡す(CI では履歴を全部取得する)"
        ) from error


def changed_worktree(repo: Path) -> tuple[str, ...]:
    output = _git(repo, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
    return tuple(entry[3:] for entry in output.split("\0") if len(entry) > 3)
