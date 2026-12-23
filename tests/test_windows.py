import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from lab import repo as lab
from mechanized_agent_dev import cli, tools

BARE_SYSTEM = """\
import os, pathlib, signal, sys
for name in ("sysconf", "killpg", "getsid", "setsid"):
    delattr(os, name)
for name in ("alarm", "SIGKILL", "SIGALRM"):
    delattr(signal, name)
from mechanized_agent_dev import cli, tools
tools.PROCESSES = pathlib.Path("no-such-place")
sys.exit(cli.main())
"""


def bare_system(repo: lab.Repo, *arguments: str) -> subprocess.CompletedProcess[str]:
    source = str(Path(cli.__file__).parents[1])
    return subprocess.run(
        [sys.executable, "-P", "-c", BARE_SYSTEM, *arguments],
        cwd=repo.path,
        env={**lab.clean_env(), "PYTHONPATH": source},
        capture_output=True,
        text=True,
        check=False,
    )


def test_every_check_runs_on_a_system_without_the_unix_calls_and_says_what_is_missing(bare: lab.Repo) -> None:
    bare.write("calc.py", lab.MODULE.replace("return left + right", "return right + left"))
    found = bare_system(bare, "check")
    assert found.returncode == 0, found.stdout + found.stderr
    assert "ok pytest 1件" in found.stdout and "ok mutation" in found.stdout
    assert found.stdout.count(tools.UNWATCHED) == 1 and "/proc" in tools.UNWATCHED
    bare.write("tests/test_calc.py", lab.TEST.replace("== 5", "== 6"))
    broken = bare_system(bare, "check")
    assert broken.returncode == 1 and "NG pytest" in broken.stdout and tools.UNWATCHED in broken.stdout


def test_a_machine_that_watches_memory_has_no_gap_to_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert tools.gaps() == () and tools.watches_memory(tools.PROCESSES)
    monkeypatch.setattr(tools, "PROCESSES", tmp_path)
    assert tools.gaps() == (tools.UNWATCHED,)
    code = "import time; held = bytearray(200 * 1024 * 1024); time.sleep(1); print(len(held))"
    found = tools.guarded([sys.executable, "-c", code], tmp_path, dict(os.environ), 60.0, tools.MEGABYTE)
    assert (found.returncode, found.stdout) == (0, f"{200 * 1024 * 1024}\n")


def test_values_the_system_does_not_know_are_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert tools.system_value("SC_NO_SUCH_NAME") is None
    assert tools.system_value("SC_PAGE_SIZE") == tools.PAGE and tools.DEFAULT_PAGE == 4096
    monkeypatch.delenv(tools.MEMORY_VARIABLE, raising=False)
    monkeypatch.delattr(os, "sysconf")
    assert tools.system_value("SC_PAGE_SIZE") is None and tools.memory_limit() is None
    monkeypatch.delattr(signal, "alarm")
    assert tools.deadline(5.0) is None


def test_without_process_groups_the_whole_tree_is_stopped_with_taskkill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(os, "killpg")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert tools.stop_session(4321) is False
    script = tmp_path / "taskkill"
    script.write_text(f"#!/bin/sh\necho \"$@\" > '{tmp_path}/asked'\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)
    assert tools.stop_session(4321) is True
    assert (tmp_path / "asked").read_text(encoding="utf-8") == "/T /F /PID 4321\n"
    script.write_text("#!/bin/sh\nexit 128\n", encoding="utf-8")
    assert tools.stop_session(4321) is False


def test_only_windows_outside_the_utf8_mode_starts_again() -> None:
    assert cli.needs_utf8("nt", 0) is True
    assert cli.needs_utf8("nt", 1) is False
    assert cli.needs_utf8("posix", 0) is False


def always(_system: str, _mode: int) -> bool:
    return True


def test_starting_again_keeps_the_arguments_the_input_and_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    probe = "import os, sys; print(sys.flags.utf8_mode, os.environ['PYTHONUTF8'], sys.argv[1:]); sys.exit(7)"
    monkeypatch.setattr(cli, "ENTRY", probe)
    monkeypatch.setattr(cli, "needs_utf8", always)
    assert cli.main(["remote", "run", "engine", "--", "tool"]) == 7
    assert capfd.readouterr().out == "1 1 ['remote', 'run', 'engine', '--', 'tool']\n"
    monkeypatch.setattr(sys, "argv", ["mad", "list"])
    assert cli.main() == 7
    assert capfd.readouterr().out == "1 1 ['list']\n"


def test_the_entry_used_to_start_again_is_the_command_itself(bare: lab.Repo) -> None:
    source = str(Path(cli.__file__).parents[1])
    found = subprocess.run(
        [sys.executable, "-P", "-X", "utf8", "-c", cli.ENTRY, "list"],
        cwd=bare.path,
        env={**lab.clean_env(), "PYTHONPATH": source},
        capture_output=True,
        text=True,
        check=False,
    )
    assert found.returncode == 0 and "pytest" in found.stdout.splitlines()


def test_output_that_is_not_utf8_is_read_without_failing(tmp_path: Path) -> None:
    code = "import sys; sys.stdout.buffer.write(bytes([0x93, 0xFA, 0x0A]))"
    found = tools.guarded([sys.executable, "-c", code], tmp_path, dict(os.environ), None, None)
    assert found.returncode == 0 and found.stdout.endswith("\n") and "\ufffd" in found.stdout
