import errno
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from lab import repo as lab
from lab import unattended
from mechanized_agent_dev import agent_run, boundary, cli, gitio, locking, run_report, systemd, worktree
from mechanized_agent_dev.agent_run import Ended, Stream
from mechanized_agent_dev.model import SYSTEMD, RunSettings

APART = RunSettings(worktree=True)
SOURCE = {"PYTHONPATH": str(Path(cli.__file__).parents[1])}
PASSING = """\
import json, os, pathlib, sys
pathlib.Path(sys.argv[1]).write_text(json.dumps([os.getcwd(), sys.argv[2:]]))
print('{"ok": true, "checks": [{"name": "x", "ok": true}]}')
"""
WINDOWS = """\
import errno, pathlib, sys, types
asked = []
def locking(descriptor, mode, count):
    asked.append((descriptor >= 0, mode, count))
    if mode == 2 and len(asked) > 2:
        raise OSError(errno.EACCES, "taken")
sys.platform = "win32"
sys.modules["fcntl"] = None
sys.modules["msvcrt"] = types.SimpleNamespace(locking=locking, LK_NBLCK=2, LK_UNLCK=0)
from mechanized_agent_dev import locking as tried
place = pathlib.Path(sys.argv[1])
with tried.hold(place) as first:
    pass
with tried.hold(place) as second:
    pass
print(asked, first, second == tried.RUNNING.format(place))
"""
HOLDING = """\
import pathlib, sys
from mechanized_agent_dev import locking
with locking.hold(pathlib.Path(".git") / locking.FILE) as problem:
    pathlib.Path(sys.argv[1]).write_text(str(problem), encoding="utf-8")
"""
ESCAPING = """\
import subprocess, sys, time
code = "import pathlib, sys, time; time.sleep(5); pathlib.Path(sys.argv[1]).write_text('x')"
subprocess.Popen([sys.executable, "-c", code, sys.argv[1]], start_new_session=True)
print("escaped", flush=True)
time.sleep(float(sys.argv[2]))
"""
FAKE_RUN = f"""\
#!{sys.executable}
import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).parent
words = sys.argv[1:]
split = words.index("--")
with (here / "asked").open("a") as handle:
    handle.write(json.dumps(words) + "\\n")
if (here / "broken").exists():
    sys.exit("no session")
cwd = next(word.partition("=")[2] for word in words if word.startswith("--working-directory="))
sys.exit(subprocess.run(words[split + 1:], cwd=cwd, env={{"FROM_MANAGER": "1"}}, restore_signals=False).returncode)
"""
FAKE_CONTROL = """\
#!/bin/sh
echo "$@" >> "$(dirname "$0")/controlled"
if [ "$2" = show ]; then cat "$(dirname "$0")/state"; fi
"""


@dataclass(frozen=True)
class Fake:
    place: Path

    def asked(self) -> list[tuple[str, ...]]:
        lines = (self.place / "asked").read_text(encoding="utf-8").splitlines()
        return [boundary.strings(boundary.json_value(line)) or () for line in lines]

    def controlled(self) -> list[str]:
        return (self.place / "controlled").read_text(encoding="utf-8").splitlines()


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    place = tmp_path / "bin"
    place.mkdir()
    for name, text in (("systemd-run", FAKE_RUN), ("systemctl", FAKE_CONTROL)):
        (place / name).write_text(text, encoding="utf-8")
        (place / name).chmod(0o755)
    (place / "state").write_text("inactive\n", encoding="utf-8")
    monkeypatch.setenv("PATH", f"{place}{os.pathsep}{os.environ['PATH']}")
    return Fake(place)


def driven(
    monkeypatch: pytest.MonkeyPatch,
    repo: lab.Repo,
    env: dict[str, str],
    settings: RunSettings = APART,
    branch: str | None = "side",
) -> run_report.Record:
    for key, value in {**{key: repo.env[key] for key in repo.env if key.startswith("GIT_")}, **env}.items():
        monkeypatch.setenv(key, value)
    checker = [sys.executable, "-c", PASSING, str(repo.path.parent / "checked")]
    return agent_run.run(repo.path, agent_run.job("指示", "題材"), settings, checker, branch)


def shell(repo: lab.Repo, text: str) -> dict[str, str]:
    script = repo.path.parent / "agent.sh"
    script.write_text(text, encoding="utf-8")
    return {agent_run.COMMAND_VARIABLE: f"sh {script}"}


def trees(repo: lab.Repo) -> int:
    return len(repo.must("git", "worktree", "list").stdout.splitlines())


def branches(repo: lab.Repo) -> list[str]:
    return repo.must("git", "branch", "--format=%(refname:short)").stdout.split()


def test_a_lock_is_taken_once_and_can_be_taken_again_after_it_ends(tmp_path: Path) -> None:
    place = tmp_path / locking.FILE
    with locking.hold(place) as first, locking.hold(place) as second, locking.hold(tmp_path / "other") as other:
        assert (first, second, other) == (None, locking.RUNNING.format(place), None)
        with locking.hold(place) as third:
            assert third == second
    with pytest.raises(KeyboardInterrupt), locking.hold(place):
        raise KeyboardInterrupt
    with locking.hold(place) as again:
        assert again is None


def test_a_lock_ends_even_if_its_descriptor_was_copied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    take, copied = locking.take, list[int]()

    def copying(descriptor: int) -> None:
        take(descriptor)
        copied.append(os.dup(descriptor))

    monkeypatch.setattr(locking, "take", copying)
    with locking.hold(tmp_path / "lock"):
        pass
    with locking.hold(tmp_path / "lock") as problem:
        assert problem is None
    for descriptor in copied:
        os.close(descriptor)


def test_a_lock_that_cannot_be_used_does_not_let_the_run_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with locking.hold(tmp_path / "absent" / "lock") as problem:
        assert problem is not None and "ロックを取れない" in problem and "直し方" in problem

    def unsupported(_descriptor: int) -> None:
        raise OSError(errno.ENOLCK, "no locks")

    monkeypatch.setattr(locking, "take", unsupported)
    with locking.hold(tmp_path / "lock") as problem:
        assert problem is not None and "no locks" in problem and "実行中である" not in problem


def test_windows_locks_the_first_byte(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-P", "-c", WINDOWS, str(tmp_path / "lock")],
        env={**os.environ, **SOURCE},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.stdout == "[(True, 2, 1), (True, 0, 1), (True, 2, 1)] None True\n", proc.stderr


def test_a_second_run_in_the_same_tree_starts_nothing(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    bare.write("half.txt", "ほかの実行の途中の変更")
    env = unattended.agent(bare, unattended.GOOD)
    with locking.hold(bare.path / ".git" / locking.FILE):
        found = driven(monkeypatch, bare, env, RunSettings())
        apart = driven(monkeypatch, bare, env)
    assert (found.ok, found.stopped_at, found.turns) == (False, agent_run.BEFORE, 0)
    assert found.reason.startswith("同じ作業ツリーで、別の mad run が実行中である") and "直し方" in found.reason
    assert "triple" not in (bare.path / "calc.py").read_text(encoding="utf-8") and apart.ok
    (bare.path / "half.txt").unlink()
    assert driven(monkeypatch, bare, env, RunSettings()).ok


def test_the_lock_is_held_while_the_agent_works_and_let_go_after_a_timeout(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    script, seen = bare.path.parent / "holding.py", bare.path.parent / "seen"
    script.write_text(HOLDING, encoding="utf-8")
    env = {**SOURCE, **shell(bare, f"{sys.executable} -P {script} {seen}\nsleep 60\n")}
    late = driven(monkeypatch, bare, env, RunSettings(timeout=5))
    assert late.stopped_at == agent_run.RUNNING and "別の mad run が実行中" in seen.read_text(encoding="utf-8")
    with locking.hold(bare.path / ".git" / locking.FILE) as problem:
        assert problem is None


def test_the_start_is_read_after_the_lock_is_taken(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    take = locking.take

    def after_another_run(descriptor: int) -> None:
        bare.must("git", "commit", "-q", "--no-verify", "--allow-empty", "-m", "another run")
        take(descriptor)

    monkeypatch.setattr(locking, "take", after_another_run)
    record = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD), RunSettings())
    assert record.ok and record.start_commit == bare.must("git", "rev-parse", "HEAD^").stdout.strip()


def test_a_run_apart_leaves_only_its_branch(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    bare.write("notes.txt", "前からある変更")
    start, before = bare.head(), bare.must("git", "status", "--porcelain").stdout
    record = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD))
    assert (record.ok, record.reason, record.branch, record.start_commit) == (True, "", "side", start)
    assert record.changed == ("calc.py", "tests/test_calc.py") and record.warnings == (agent_run.NOT_INCLUDED,)
    assert bare.must("git", "rev-parse", "side").stdout.strip() == record.end_commit != start
    assert (bare.head(), bare.must("git", "status", "--porcelain").stdout, trees(bare)) == (start, before, 1)
    where, words = boundary.items(boundary.json_value((bare.path.parent / "checked").read_text(encoding="utf-8"))) or []
    assert words == ["check", "--since", start, "--json"]
    place = Path(str(where))
    assert place.name == bare.path.name and place != bare.path and not place.parent.exists()


def test_a_failed_run_apart_without_a_commit_leaves_nothing(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    record = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD, commit=False))
    assert (record.stopped_at, record.branch) == (agent_run.RESULT, "")
    assert record.warnings == (
        "commit していない変更 2件を、一時の作業ツリーと一緒に消した: calc.py, tests/test_calc.py",
        "commit が増えなかったので、作業ブランチ side を消した",
    )
    assert (branches(bare), trees(bare), bare.must("git", "status", "--porcelain").stdout) == (["main"], 1, "")
    assert driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD)).ok


def test_a_failed_run_apart_keeps_the_commits_it_made(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    env = unattended.agent(bare, unattended.GOOD, code=3)
    record = driven(monkeypatch, bare, env, branch=None)
    assert (record.stopped_at, record.warnings) == (agent_run.RUNNING, ()) and record.branch.startswith("mad-run/")
    assert branches(bare) == [record.branch, "main"] or branches(bare) == ["main", record.branch]
    assert bare.must("git", "rev-parse", record.branch).stdout.strip() == record.end_commit != record.start_commit
    assert re.fullmatch(r"mad-run/\d{8}-\d{6}-[0-9a-f]{8}", record.branch)
    assert worktree.branch_name() != worktree.branch_name()


def test_a_branch_that_exists_is_not_touched(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    bare.must("git", "branch", "side")
    for name in ("side", "a..b", ""):
        record = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD), branch=name)
        assert (record.stopped_at, record.branch, record.turns) == (agent_run.BEFORE, "", 0)
        assert record.reason.startswith("一時の作業ツリーを作れない: git branch")
    assert (branches(bare), trees(bare)) == (["main", "side"], 1)


def test_commits_outside_the_working_branch_are_not_a_pass(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    commit = "echo x > new.txt; git add -A; git commit -q --no-verify -m elsewhere\n"
    record = driven(monkeypatch, bare, shell(bare, f"git switch -q -c elsewhere\n{commit}"))
    assert (record.ok, record.stopped_at, record.branch) == (False, agent_run.RESULT, "")
    assert "作業ブランチ side の先頭が" in record.reason and f"git branch <名前> {record.end_commit}" in record.reason
    assert branches(bare) == ["elsewhere", "main"]
    failed = driven(monkeypatch, bare, shell(bare, f"git switch -q --detach\n{commit}exit 5\n"))
    assert failed.stopped_at == agent_run.RUNNING and "先頭が、終わったときの commit と違う" in failed.warnings[1]


def test_an_interrupted_run_apart_is_cleaned_up(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = list[Path]()

    def interrupted(_arguments: object, tree: Path, *_rest: object) -> Ended:
        seen.append(tree)
        raise KeyboardInterrupt

    monkeypatch.setattr(agent_run, "execute", interrupted)
    with pytest.raises(KeyboardInterrupt):
        driven(monkeypatch, bare, {})
    assert (branches(bare), trees(bare), seen[0].parent.exists()) == (["main"], 1, False)


def test_a_tree_the_agent_broke_is_still_removed(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    record = driven(monkeypatch, bare, shell(bare, "rm .git; echo x > left\n"))
    assert (record.ok, record.stopped_at, record.branch) == (False, agent_run.RUNNING, "")
    assert any("残った変更を読めないまま" in line for line in record.warnings)
    assert (branches(bare), trees(bare)) == (["main"], 1)


def test_a_tree_the_agent_removed_is_still_reported(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    record = driven(monkeypatch, bare, shell(bare, 'place=$(pwd); cd /; rm -r "$(dirname "$place")"\n'))
    assert (record.ok, record.stopped_at, record.branch) == (False, agent_run.RUNNING, "")
    assert "リポジトリを読めない" in record.reason and not any("片付けられなかった" in line for line in record.warnings)
    assert (branches(bare), trees(bare)) == (["main"], 1)


def test_a_tree_that_cannot_be_cleared_is_told_with_the_reason(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "file").write_text("x", encoding="utf-8")
    left = worktree.remove(worktree.Place(tmp_path, tmp_path / "file", tmp_path / "file" / "x", "side", "a"))
    assert left.branch == "" and left.trouble.startswith(f"残った場所: {tmp_path / 'file'} git worktree remove")


def test_a_tree_that_cannot_be_made_leaves_no_branch(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = list[Path]()

    def failing(_repo: Path, tree: Path, _branch: str) -> None:
        seen.append(tree)
        raise gitio.GitError("場所が無い")

    monkeypatch.setattr(gitio, "add_worktree", failing)
    record = driven(monkeypatch, bare, {})
    assert (record.stopped_at, record.reason) == (agent_run.BEFORE, "一時の作業ツリーを作れない: 場所が無い")
    assert (branches(bare), seen[0].parent.exists()) == (["main"], False)


def test_a_tree_that_stays_is_told(tmp_path: Path) -> None:
    place = worktree.Place(tmp_path, tmp_path / "holder", tmp_path / "holder" / "x", "side", "a")
    record = run_report.Record("", "", True, None, "", "a", "b", 1.0)
    told = agent_run.settled(record, place, "b", (), worktree.Left("side", "理由"))
    assert told.ok and told.branch == "side" and len(told.warnings) == 1
    assert told.warnings[0].startswith("一時の作業ツリーを片付けられなかった: 理由")


def test_a_repository_without_a_commit_is_not_separated(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    record = agent_run.run(tmp_path, agent_run.job("x", None), APART, [])
    assert (record.stopped_at, record.reason) == (agent_run.BEFORE, agent_run.NO_COMMIT)


def test_code_installed_from_the_original_tree_is_read_from_the_separate_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, tree = tmp_path / "root", tmp_path / "tree"
    (tree / "src").mkdir(parents=True)
    paths = [str(root / "src"), "", str(root / ".venv" / "site"), str(tmp_path / "far")]
    assert worktree.moved(root, tree, paths) == (str(tree / "src"),)
    monkeypatch.setattr(sys, "path", [*paths, *sys.path])
    assert agent_run.sourced({"A": "1"}, root, tree) == {"A": "1", "PYTHONPATH": str(tree / "src")}
    joined = agent_run.sourced({"PYTHONPATH": "old"}, root, tree)
    assert joined == {"PYTHONPATH": f"{tree / 'src'}{os.pathsep}old"}
    assert agent_run.sourced({"A": "1"}, tmp_path / "none", tree) == {"A": "1"}


def test_a_terminated_run_cleans_up_before_it_ends(bare: lab.Repo) -> None:
    started = bare.path.parent / "started"
    env = {**bare.env, **SOURCE, **shell(bare, f"touch {started}\nsleep 60\n")}
    words = [sys.executable, "-P", "-c", cli.ENTRY, "run", "x", "--worktree", "--branch", "side"]
    process = subprocess.Popen(words, cwd=bare.path, env=env, stdout=subprocess.DEVNULL)
    limit = time.monotonic() + 30
    while not started.exists() and time.monotonic() < limit:
        time.sleep(0.1)
    assert started.exists() and trees(bare) == 2
    process.terminate()
    assert process.wait(30) == 128 + signal.SIGTERM
    assert (branches(bare), trees(bare)) == (["main"], 1)


def test_the_signal_handler_is_put_back() -> None:
    before = signal.getsignal(signal.SIGTERM)
    with cli.cleaning_up_when_stopped():
        assert signal.getsignal(signal.SIGTERM) is cli.leave
    assert signal.getsignal(signal.SIGTERM) is before
    with pytest.raises(SystemExit) as caught:
        cli.leave(15, None)
    assert caught.value.code == 143


def test_the_agent_is_started_in_a_unit_with_exactly_its_own_environment(fake: Fake, tmp_path: Path) -> None:
    script = (
        "import json, os, sys; print(json.dumps([sys.argv[1], sys.stdin.read(), os.getcwd(), dict(os.environ)]));"
        "print('e', file=sys.stderr); sys.exit(4)"
    )
    env = {"PATH": os.environ["PATH"], "SECRET": "見えない\n値"}
    ended = agent_run.execute([sys.executable, "-I", "-c", script, "$HOME ${X}"], tmp_path, env, "指示", 30, SYSTEMD)
    word, given, cwd, seen = boundary.items(boundary.json_value(ended.out)) or []
    assert (ended.code, ended.err, ended.left) == (4, "e\n", "")
    assert (word, given, cwd) == ("$HOME ${X}", "指示", str(tmp_path))
    received = boundary.table(seen) or {}
    assert {key: received.get(key) for key in env} == env and "FROM_MANAGER" not in received
    words = fake.asked()[0]
    unit = words[5].removeprefix("--unit=")
    assert words[:5] == ("--user", "--wait", "--pipe", "--collect", "--quiet")
    assert unit.startswith("mad-run-") and unit.endswith(".service") and unit != systemd.unit_name()
    assert words[6:11] == (
        f"--working-directory={tmp_path}",
        "--property=KillMode=control-group",
        "--property=KillSignal=SIGKILL",
        "--property=RuntimeMaxSec=60",
        "--",
    )
    assert "SECRET" not in "".join(words) and "見えない" not in "".join(words)
    assert fake.controlled() == [f"--user stop {unit}", f"--user show --property=ActiveState --value {unit}"]


def test_the_unit_is_stopped_when_the_time_runs_out(fake: Fake, tmp_path: Path) -> None:
    (fake.place / "state").write_text("active\n", encoding="utf-8")
    ended = agent_run.execute(["sleep", "60"], tmp_path, {"PATH": os.environ["PATH"]}, "", 1, SYSTEMD)
    assert ended.code is None and fake.controlled()[0] == f"--user stop {ended.left}"
    told = agent_run.trouble(ended, Stream(), RunSettings(), False) or ""
    assert f"確かめられない: {ended.left}" in told and "直し方" in told


def test_a_command_that_is_absent_is_told_from_inside_the_unit(fake: Fake, tmp_path: Path) -> None:
    ended = agent_run.execute(["no-such-agent"], tmp_path, {"PATH": "/usr/bin"}, "", 30, SYSTEMD)
    assert ended.code == 127 and ended.err.startswith("起動できなかった") and "no-such-agent" in ended.err
    assert len(fake.asked()) == 1


def test_isolation_that_cannot_be_given_starts_nothing(
    bare: lab.Repo, fake: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert systemd.problem("none") is None and not (fake.place / "asked").exists()
    assert systemd.problem(SYSTEMD) is None and len(fake.asked()) == 1
    (fake.place / "broken").touch()
    env = unattended.agent(bare, unattended.GOOD)
    for worktree_too in (False, True):
        record = driven(monkeypatch, bare, env, RunSettings(isolate=SYSTEMD, worktree=worktree_too))
        assert (record.ok, record.stopped_at) == (False, agent_run.BEFORE)
        assert "動かない(終了コード 1): no session" in record.reason and "--isolate none にする" in record.reason
    assert "triple" not in (bare.path / "calc.py").read_text(encoding="utf-8") and branches(bare) == ["main"]
    monkeypatch.setenv("PATH", str(tmp_path))
    absent = systemd.problem(SYSTEMD) or ""
    assert "コマンドが無い: systemd-run, systemctl" in absent and systemd.FIX in absent
    assert systemd.asked(["no-such-command"])[0] == 1 and systemd.stop("x") is False


def test_a_real_unit_leaves_no_process_that_escaped_its_session(tmp_path: Path) -> None:
    problem = systemd.problem(SYSTEMD)
    if problem is not None:
        assert systemd.FIX in problem
        return
    env = dict(os.environ)
    runs = [("none", "60", 2.0, None), (SYSTEMD, "60", 2.0, None), (SYSTEMD, "0", 30.0, 0)]
    for index, (isolate, seconds, limit, code) in enumerate(runs):
        words = [sys.executable, "-c", ESCAPING, str(tmp_path / f"survived{index}"), seconds]
        ended = agent_run.execute(words, tmp_path, env, "", limit, isolate)
        assert ended == Ended(code, "escaped\n", "")
    time.sleep(6)
    assert [path.name for path in tmp_path.iterdir()] == ["survived0"]


def test_a_real_unit_starts_the_agent_as_it_would_be_without_one(tmp_path: Path) -> None:
    words = ["sh", "-c", "cat; pwd; echo $A; echo e >&2; exit 7"]
    env = {"PATH": os.environ["PATH"], "A": "$B 値"}
    plain = agent_run.execute(words, tmp_path, env, "指示\n", 30)
    isolate = SYSTEMD if systemd.problem(SYSTEMD) is None else "none"
    assert plain.code == 7 and agent_run.execute(words, tmp_path, env, "指示\n", 30, isolate) == plain
    signals = agent_run.execute(["sh", "-c", "grep ^SigIgn: /proc/self/status"], tmp_path, env, "", 30, isolate)
    mask = int(signals.out.split()[1], 16)
    restored = (1 << (signal.SIGPIPE - 1)) | (1 << (signal.SIGXFSZ - 1))
    assert signals.code == 0 and mask & restored == 0
