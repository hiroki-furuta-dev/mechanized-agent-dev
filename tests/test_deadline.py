import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from lab import manual
from lab import repo as lab
from lab import stop as scenarios
from mechanized_agent_dev import boundary, checks, gitio, passed, stop, tools
from mechanized_agent_dev.model import Check, Config, Context, Result

SPAWNING_TEST = """\
import pathlib
import subprocess
import sys
import time


def test_slow() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pathlib.Path(__file__).with_name("child.pid").write_text(str(child.pid))
    time.sleep(60)
"""
WAITING_REVIEWER = """\
import json
import pathlib
import sys
import time

sys.stdin.read()
calls = pathlib.Path(__file__).with_name("calls")
with calls.open("a") as handle:
    handle.write("x")
for _ in range(200):
    if len(calls.read_text()) >= int(sys.argv[1]):
        break
    time.sleep(0.1)
together = len(calls.read_text()) >= int(sys.argv[1])
print(json.dumps({"result": "OK" if together else "NG\\n1つずつ呼ばれた"}))
"""


def gone(pid: int) -> bool:
    state = tools.PROCESSES / str(pid) / "stat"
    try:
        return state.read_text(encoding="utf-8").rpartition(")")[2].split()[0] == "Z"
    except OSError:
        return True


def reviewed(repo: lab.Repo) -> None:
    repo.write("pyproject.toml", scenarios.REVIEWED["pyproject.toml"])
    repo.must("git", "commit", "-q", "--no-verify", "-am", "reviewer")


def nothing(_config: Config, _fast: bool = False, root: Path | None = None) -> dict[str, Check]:
    assert root is not None
    return {}


def never(_config: Config, _fast: bool = False, root: Path | None = None) -> dict[str, Check]:
    assert root is not None

    def run(_context: Context) -> Result:
        raise AssertionError("検査を実行した")

    return {"never": run}


def test_the_stop_check_ends_itself_before_the_hook_is_cancelled() -> None:
    text = (lab.TEMPLATE_ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8")
    hooks = boundary.table((boundary.table(boundary.json_value(text)) or {}).get("hooks")) or {}
    limits = [
        limit
        for limit in range(1, 3601)
        if f'"command": "uv run mad hook stop", "timeout": {limit}}}' in text and "Stop" in hooks
    ]
    assert len(limits) == 1 and stop.STOP_SECONDS + 60 <= limits[0]


def test_a_run_past_the_allowance_is_stopped_with_its_children_and_says_out_of_time(tmp_path: Path) -> None:
    script = "import pathlib, subprocess, sys, time\nchild = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\npathlib.Path('pid').write_text(str(child.pid))\ntime.sleep(60)\n"
    started = time.monotonic()
    with tools.within(1.5), pytest.raises(tools.OutOfTimeError):
        tools.guarded([sys.executable, "-c", script], tmp_path, dict(os.environ), None, None)
    assert time.monotonic() - started < 15.0 and tools.ALLOWANCE.ends is None
    time.sleep(0.5)
    assert gone(int((tmp_path / "pid").read_text(encoding="utf-8")))
    with tools.within(-1.0), pytest.raises(tools.OutOfTimeError):
        tools.guarded([sys.executable, "-c", "open('ran', 'w')"], tmp_path, dict(os.environ), 60.0, None)
    assert not (tmp_path / "ran").exists()
    with tools.within(60.0), pytest.raises(subprocess.TimeoutExpired):
        tools.guarded([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, dict(os.environ), 1.0, None)


def test_checks_that_do_not_end_send_the_agent_back_three_times_and_then_tell_the_person(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    manual_change = bare.path / "tests" / "test_calc.py"
    manual_change.write_text(SPAWNING_TEST, encoding="utf-8")
    monkeypatch.setattr(stop, "STOP_SECONDS", 6.0)
    first = stop.decide(bare.path) or {}
    assert first.get("decision") == "block"
    reason = first["reason"]
    assert reason.startswith(f"NG {stop.TIME_KEY}\n") and "直し方: uv run mad check --since HEAD を" in reason
    assert "6 秒で終わらなかった" in reason and "差し戻し 1/3 回目" in reason
    child = bare.path / "tests" / "child.pid"
    if child.is_file():
        time.sleep(0.5)
        assert gone(int(child.read_text(encoding="utf-8")))
        child.unlink()
    monkeypatch.setattr(stop, "STOP_SECONDS", -1.0)
    assert [(stop.decide(bare.path) or {}).get("decision") for _ in range(2)] == ["block", "block"]
    last = stop.decide(bare.path) or {}
    assert "decision" not in last and "人が確かめる: out-of-time" in last["systemMessage"]
    assert stop.TIME_KEY in (bare.path / ".git" / stop.UNRESOLVED_FILE).read_text(encoding="utf-8")


def test_a_reviewer_that_does_not_end_is_out_of_time_and_not_a_pass(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviewed(bare)
    scenarios.good(bare)
    monkeypatch.setattr(checks, "selected", nothing)
    monkeypatch.setattr(stop, "STOP_SECONDS", 1.0)
    monkeypatch.setenv(stop.REVIEWER_COMMAND, f"{sys.executable} -c 'import time; time.sleep(60)'")
    started = time.monotonic()
    found = stop.decide(bare.path) or {}
    assert found.get("decision") == "block" and stop.TIME_KEY in found["reason"]
    assert time.monotonic() - started < 15.0


def test_the_parts_of_a_long_diff_are_reviewed_at_the_same_time(
    bare: lab.Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "waiting.py"
    script.write_text(WAITING_REVIEWER, encoding="utf-8")
    monkeypatch.setenv(stop.REVIEWER_COMMAND, f"{sys.executable} {script} 3")
    piece = f"diff --git a/x b/x\n{'+' * (stop.DIFF_LIMIT - 100)}\n"
    assert len(stop.chunks(piece * 3) or []) == 3
    assert stop.review(bare.path, piece * 3, (), "") == (stop.AGREED, "")


def test_a_pass_of_the_same_content_skips_the_checks_but_not_the_reviewer_and_says_so(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviewed(bare)
    scenarios.good(bare)
    assert bare.mad("check").returncode == 0
    monkeypatch.setattr(checks, "selected", never)
    for name, value in scenarios.stub(bare, "OK").items():
        monkeypatch.setenv(name, value)
    assert stop.decide(bare.path) == {"systemMessage": stop.SKIPPED} and scenarios.calls(bare) == 1
    assert stop.decide(bare.path) is None and scenarios.calls(bare) == 1


def test_a_finding_after_skipped_checks_also_says_they_were_skipped(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviewed(bare)
    scenarios.good(bare)
    passed.remember(bare.path, passed.key(bare.path, "HEAD"))
    for name, value in scenarios.stub(bare, scenarios.FINDING).items():
        monkeypatch.setenv(name, value)
    found = stop.decide(bare.path) or {}
    assert found.get("decision") == "block" and stop.SKIPPED in found["reason"] and "NG reviewer" in found["reason"]


def another() -> str:
    return "another"


def test_the_key_changes_with_every_part_of_the_content(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    bare.write(".gitignore", "ignored/\n")
    seen = [passed.key(bare.path, "HEAD")]

    def changed() -> bool:
        seen.append(passed.key(bare.path, "HEAD"))
        return seen[-1] not in seen[:-1]

    assert not changed()
    bare.write("ignored/note.txt", "x")
    assert not changed()
    bare.write("calc.py", manual.TRIPLE_MODULE)
    assert changed()
    bare.write("extra.txt", "one")
    assert changed()
    bare.write("extra.txt", "two")
    assert changed()
    (bare.path / "extra.txt").chmod(0o755)
    assert changed()
    (bare.path / "link").symlink_to("extra.txt")
    assert changed()
    (bare.path / "calc.py").unlink()
    assert changed()
    bare.write("pyproject.toml", scenarios.REVIEWED["pyproject.toml"])
    assert changed()
    start = bare.head()
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "--no-verify", "-m", "work")
    assert changed()
    assert passed.key(bare.path, start) != passed.key(bare.path, "HEAD") == passed.key(bare.path, bare.head())
    monkeypatch.setattr(passed, "version", another)
    assert changed()


def test_only_a_whole_pass_without_permission_is_recorded(bare: lab.Repo) -> None:
    scenarios.good(bare)
    for arguments, extra in (
        (("check", "--fast"), None),
        (("check",), {"MAD_ALLOW_PROTECTED": "1"}),
        (("check",), {"MAD_ALLOW_WEAKENING": "1"}),
        (("check", "--base", "HEAD"), None),
    ):
        assert bare.mad(*arguments, extra_env=extra).returncode == 0
        assert passed.recorded(bare.path) == []
    bare.write("calc.py", manual.TRIPLE_MODULE.replace("value * 3", "value * 2"))
    assert bare.mad("check").returncode == 1 and passed.recorded(bare.path) == []
    scenarios.good(bare)
    assert bare.mad("check").returncode == 0
    assert passed.recorded(bare.path) == [passed.key(bare.path, "HEAD")]


def test_since_covers_commits_and_the_worktree_like_the_stop_check(bare: lab.Repo) -> None:
    start = bare.head()
    before = (bare.path / "pyproject.toml").read_text(encoding="utf-8")
    reviewed(bare)
    scenarios.good(bare)
    assert bare.mad("check").returncode == 0
    assert passed.key(bare.path, start) not in passed.recorded(bare.path)
    found = bare.mad("check", "--since", start)
    assert found.returncode == 1 and "NG protected" in found.stdout and "ok mutation 3件" in found.stdout
    bare.write("pyproject.toml", before)
    assert bare.mad("check", "--since", start).returncode == 0
    assert passed.key(bare.path, start) in passed.recorded(bare.path)
    assert bare.mad("check", "--since", "no-such-ref").returncode == 2


def test_the_record_keeps_the_latest_passes_once_each(bare: lab.Repo) -> None:
    for number in range(passed.KEPT + 5):
        passed.remember(bare.path, f"key{number}")
    passed.remember(bare.path, "key10")
    kept = passed.recorded(bare.path)
    assert len(kept) == passed.KEPT == 50 and kept[-1] == "key10" and kept.count("key10") == 1 and "key4" not in kept
    assert gitio.commit_of(bare.path, "no-such-ref") == ""
