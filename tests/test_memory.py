import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from lab import repo as lab
from mechanized_agent_dev import cli, cpp, csharp, project, tools
from mechanized_agent_dev.checks import python_mutation, python_tests
from mechanized_agent_dev.model import Config, Context

GROW = "import time\nheld = bytearray(300 * 1024 * 1024)\ntime.sleep(30)\n"
GROWING_TEST = "import time\n\n\ndef test_grows() -> None:\n    held = bytearray(300 * 1024 * 1024)\n    time.sleep(30)\n    assert held\n"
SPAWN = (
    "import pathlib, subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "pathlib.Path('child.txt').write_text(str(child.pid))\n"
    "time.sleep(60)\n"
)


def process(table: Path, pid: str, session: int, pages: object, name: str = "py") -> None:
    (table / pid).mkdir()
    (table / pid / "stat").write_text(f"{pid} ({name}) S 1 {pid} {session} 0 -1", encoding="utf-8")
    (table / pid / "statm").write_text(f"900 {pages} 3", encoding="utf-8")


def test_the_memory_of_a_session_is_the_sum_of_its_processes(tmp_path: Path) -> None:
    process(tmp_path, "10", 10, 5)
    process(tmp_path, "11", 10, 7, name="a ) b (c")
    process(tmp_path, "12", 99, 1000)
    process(tmp_path, "13", 10, "many")
    (tmp_path / "14").mkdir()
    (tmp_path / "15").mkdir()
    (tmp_path / "15" / "stat").write_text("15 (short) S", encoding="utf-8")
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "stat").write_text("16 (self) S 1 16 10 0", encoding="utf-8")
    (tmp_path / "self" / "statm").write_text("900 4000 3", encoding="utf-8")
    assert tools.session_memory(10, tmp_path) == 12 * tools.PAGE
    assert tools.session_memory(99, tmp_path) == 1000 * tools.PAGE
    assert tools.session_memory(7, tmp_path) == 0
    assert tools.PAGE == os.sysconf("SC_PAGE_SIZE") and tools.PROCESSES == Path("/proc")
    assert tools.session_memory(os.getsid(0), tools.PROCESSES) > tools.MEGABYTE == 1048576


def test_the_limit_is_half_of_the_machine_unless_the_variable_says_otherwise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(tools.MEMORY_VARIABLE, raising=False)
    whole = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    assert tools.memory_limit() == int(whole * 0.5)
    for asked, expected in (("300", 300 * 1048576), ("1", 1048576), ("0", int(whole * 0.5)), ("x", int(whole * 0.5))):
        monkeypatch.setenv(tools.MEMORY_VARIABLE, asked)
        assert tools.memory_limit() == expected
    assert tools.MEMORY_VARIABLE == "MAD_TEST_MEMORY_MB"

    def unknown(_name: str) -> int:
        raise ValueError("unknown")

    monkeypatch.setenv(tools.MEMORY_VARIABLE, "-5")
    monkeypatch.setattr(os, "sysconf", unknown)
    assert tools.memory_limit() is None


def test_stopping_a_session_that_is_gone_says_so() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    assert tools.stop_session(child.pid) is True
    assert child.wait(timeout=10) == -9
    assert tools.stop_session(child.pid) is False


def test_the_watcher_stops_a_session_over_the_limit_and_leaves_one_under_it(tmp_path: Path) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    process(tmp_path, "10", child.pid, 100)
    done, over = threading.Event(), threading.Event()
    under = threading.Thread(target=tools.watch, args=(child.pid, 100 * tools.PAGE, done, over, tmp_path))
    under.start()
    time.sleep(tools.POLL * 3)
    assert under.is_alive() and not over.is_set() and child.poll() is None
    done.set()
    under.join(timeout=5)
    assert not under.is_alive() and not over.is_set() and child.poll() is None
    started = time.monotonic()
    tools.watch(child.pid, 100 * tools.PAGE - 1, threading.Event(), over, tmp_path)
    assert over.is_set() and child.wait(timeout=10) == -9
    assert tools.POLL <= time.monotonic() - started < 5.0 and tools.POLL == 0.5


def test_a_guarded_run_returns_what_the_command_printed(tmp_path: Path) -> None:
    code = "import os, sys; print(os.getsid(0) == os.getpid(), os.getcwd()); print('err', file=sys.stderr); sys.exit(3)"
    for limit in (None, 2**40):
        found = tools.guarded([sys.executable, "-c", code], tmp_path, dict(os.environ), None, limit)
        assert (found.returncode, found.stdout, found.stderr) == (3, f"True {tmp_path}\n", "err\n")
    assert threading.active_count() == 1


def test_a_guarded_run_over_the_memory_limit_is_stopped_and_says_why(tmp_path: Path) -> None:
    started = time.monotonic()
    found = tools.guarded([sys.executable, "-c", GROW], tmp_path, dict(os.environ), 60.0, 100 * tools.MEGABYTE)
    assert time.monotonic() - started < 15.0
    assert found.returncode == tools.MEMORY_CODE == 137
    assert found.stderr.endswith(tools.OVER_MEMORY.format(100)) and "上限(100 MB)" in found.stderr
    free = tools.guarded([sys.executable, "-c", GROW.replace("30", "0")], tmp_path, dict(os.environ), 60.0, None)
    assert (free.returncode, free.stderr) == (0, "")


def test_a_guarded_run_past_its_time_limit_takes_its_children_with_it(tmp_path: Path) -> None:
    with pytest.raises(subprocess.TimeoutExpired):
        tools.guarded([sys.executable, "-c", SPAWN], tmp_path, dict(os.environ), 2.0, 2**40)
    child = int((tmp_path / "child.txt").read_text(encoding="utf-8"))
    time.sleep(1.0)
    state = (
        (tools.PROCESSES / str(child) / "stat").read_text(encoding="utf-8")
        if (tools.PROCESSES / str(child)).exists()
        else ""
    )
    assert state == "" or state.rpartition(")")[2].split()[0] == "Z"


def test_a_test_run_over_the_memory_limit_fails_the_checks_that_run_tests(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare.write("tests/test_calc.py", GROWING_TEST)
    monkeypatch.setenv(tools.MEMORY_VARIABLE, "150")
    started = time.monotonic()
    proc = tools.pytest(bare.path, timeout=60.0)
    assert proc.returncode == 137 and "上限(150 MB)" in proc.stderr and time.monotonic() - started < 20.0
    failed, lines, tests = python_mutation.test_run(bare.path, 60.0)
    assert failed is True and tests == () and "上限(150 MB)" in lines[-1]
    found = python_tests.run(Context(bare.path, Config("python", ()), (), False, frozenset()))
    assert found.ok is False and any("上限(150 MB)" in message for message in found.messages)


def test_the_help_of_check_names_the_memory_variable(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["check", "--help"])
    printed = "".join(capsys.readouterr().out.split())
    assert "環境変数MAD_TEST_MEMORY_MB=数:テストの実行が使ってよいメモリの上限(MB)" in printed
    assert "既定は機械のメモリの半分" in printed and "環境変数MAD_ALLOW_PROTECTED=1:" in printed


def test_a_watched_run_passes_its_environment_and_joins_both_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = "import os, sys; print(os.environ.get('MAD_PROBE', 'unset')); print('late', file=sys.stderr); sys.exit(3)"
    monkeypatch.setenv("MAD_PROBE", "inherited")
    assert tools.watched([sys.executable, "-c", script], tmp_path) == (3, "inherited\nlate\n")
    assert tools.watched([sys.executable, "-c", script], tmp_path, {"MAD_PROBE": "given"}) == (3, "given\nlate\n")
    assert tools.watched([sys.executable, "-c", "import os; print(os.getcwd())"], tmp_path)[1].strip() == str(tmp_path)


def test_code_of_the_repository_run_by_a_check_is_stopped_over_the_memory_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(tools.MEMORY_VARIABLE, "100")
    over = tools.OVER_MEMORY.format(100).strip().splitlines()[-1]
    started = time.monotonic()
    code, text = tools.watched([sys.executable, "-c", GROW], tmp_path)
    assert code == tools.MEMORY_CODE and text.endswith(tools.OVER_MEMORY.format(100))
    (tmp_path / "grow.py").write_text(GROW, encoding="utf-8")
    code, lines = project.execute(tmp_path, "grow.py", ())
    assert code == tools.MEMORY_CODE and lines[-1] == over
    code, lines = cpp.run([sys.executable, "-c", GROW], tmp_path)
    assert code == tools.MEMORY_CODE and lines[-1] == over
    code, lines = csharp.run([sys.executable, "-c", GROW], tmp_path, tmp_path / "out")
    assert code == tools.MEMORY_CODE and lines[-1] == over
    assert time.monotonic() - started < 40.0
