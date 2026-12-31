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


def blob(repo: Path, spec: str) -> bytes | None:
    proc = subprocess.run(["git", "cat-file", "blob", spec], cwd=repo, capture_output=True, check=False)
    return proc.stdout if proc.returncode == 0 else None


def changed_against(repo: Path, ref: str) -> tuple[str, ...]:
    tracked = _names(_git(repo, "diff", "--no-renames", "--name-only", "-z", ref))
    untracked = _names(_git(repo, "ls-files", "-z", "--others", "--exclude-standard"))
    return tuple(dict.fromkeys((*tracked, *untracked)))


def diff_text(repo: Path, ref: str) -> str:
    return _git(repo, "diff", "--no-renames", ref)


def line_diff(repo: Path, before: str, after: str | None, path: str) -> str:
    ends = (before,) if after is None else (before, after)
    return _git(repo, "diff", "--no-renames", "-U0", *ends, "--", path)


def has_ref(repo: Path, ref: str) -> bool:
    proc = subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=repo, capture_output=True, check=False)
    return proc.returncode == 0


def commit_of(repo: Path, ref: str) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", ref], cwd=repo, capture_output=True, text=True, check=False
    )
    return proc.stdout.strip()


def all_files(repo: Path) -> tuple[str, ...]:
    return tuple(sorted(set(_names(_git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")))))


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


def hook_file(repo: Path, name: str) -> Path:
    return repo / _git(repo, "rev-parse", "--git-path", f"hooks/{name}").strip()


def common_dir(repo: Path) -> Path:
    return (repo / _git(repo, "rev-parse", "--git-common-dir").strip()).resolve()


def merge_base(repo: Path, base: str) -> str:
    return _git(repo, "merge-base", base, "HEAD").strip()


def current_branch(repo: Path) -> str:
    return _git(repo, "branch", "--show-current").strip()


def add_branch(repo: Path, name: str, start: str) -> None:
    _git(repo, "branch", "--no-track", "--", name, start)


def add_worktree(repo: Path, tree: Path, branch: str) -> None:
    _git(repo, "worktree", "add", "-q", str(tree), branch)


def remove_worktree(repo: Path, tree: Path) -> None:
    _git(repo, "worktree", "remove", "--force", "--force", str(tree))


def drop_ref(repo: Path, ref: str, expected: str) -> None:
    _git(repo, "update-ref", "-d", ref, expected)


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


CHECKED_FILE = "mad-checked-trees"
CHECKED_KEPT = 500


def reflog(repo: Path) -> list[tuple[str, str]]:
    proc = subprocess.run(
        ["git", "reflog", "show", "HEAD", "--format=%H%x00%gs"], cwd=repo, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        return []
    pairs = [line.split("\0", 1) for line in proc.stdout.splitlines() if "\0" in line]
    return [(commit, action) for commit, action in pairs]


def tree_of(repo: Path, commit: str) -> str:
    return _git(repo, "rev-parse", f"{commit}^{{tree}}").strip()


def subject(repo: Path, commit: str) -> str:
    return _git(repo, "log", "-1", "--format=%s", commit).strip()


def is_ancestor(repo: Path, commit: str) -> bool:
    proc = subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=repo, capture_output=True, check=False
    )
    return proc.returncode == 0


def has_unstaged(repo: Path) -> bool:
    proc = subprocess.run(["git", "diff", "--quiet"], cwd=repo, capture_output=True, check=False)
    return proc.returncode != 0


def checked_trees(repo: Path) -> frozenset[str]:
    path = Path(git_dir(repo)) / CHECKED_FILE
    return frozenset(path.read_text(encoding="utf-8").split()) if path.is_file() else frozenset()


def remember_checked_tree(repo: Path) -> None:
    path = Path(git_dir(repo)) / CHECKED_FILE
    before = path.read_text(encoding="utf-8").split() if path.is_file() else []
    kept = [*before, _git(repo, "write-tree").strip()][-CHECKED_KEPT:]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")


def commits_since(repo: Path, base: str) -> tuple[str, ...]:
    return tuple(_git(repo, "rev-list", "--reverse", "--no-merges", f"{base}..HEAD").split())


def changed_between(repo: Path, before: str, after: str) -> tuple[str, ...]:
    return _names(_git(repo, "diff", "--no-renames", "--name-only", "-z", before, after))


def head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").strip()


def index_entries(repo: Path, *paths: str) -> str:
    return _git(repo, "--literal-pathspecs", "ls-files", "-s", "-z", "--", *paths)


def unstaged_in(repo: Path, *paths: str) -> tuple[str, ...]:
    listed = _git(repo, "--literal-pathspecs", "ls-files", "-z", "-m", "-d", "-o", "--exclude-standard", "--", *paths)
    return tuple(dict.fromkeys(_names(listed)))
