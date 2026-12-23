import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

from lab import machine
from lab.machine import Place, Row
from lab.repo import TEMPLATE_ROOT
from mechanized_agent_dev import tools


def test_the_whole_probe_passes_on_this_machine_and_names_no_place(capsys: pytest.CaptureFixture[str]) -> None:
    assert machine.main() == 0
    shown = capsys.readouterr().out
    assert "まとめ: 6 件のうち 6 件が合格" in shown and shown.count("合格 | ") == 6 and "不合格 |" not in shown
    for word in (str(Path.home()), Path.home().name, platform.node(), str(TEMPLATE_ROOT), "mad-probe-"):
        assert word not in shown


def test_a_result_that_differs_is_a_failure_with_the_end_of_the_output() -> None:
    assert machine.judged("x", (0, "ok a\nok b"), 0, "ok a") == Row("x", True, "")
    wrong = machine.judged("x", (1, "ok a"), 0, "ok a")
    assert not wrong.ok and "終了コード 1(期待は 0)" in wrong.note
    missing = machine.judged("x", (0, "\n".join(f"line {number}" for number in range(20))), 0, "ok a")
    assert not missing.ok and "ok a" in missing.note and "line 8\n" in missing.note and "line 7\n" not in missing.note


def test_places_and_names_are_hidden_longest_first_in_any_case() -> None:
    words = ["C:\\Users\\Taro", "Taro", "", "DESK-1"]
    assert machine.masked("c:\\users\\taro\\x by TARO on desk-1", words) == "***\\x by *** on ***"


def test_a_step_that_breaks_is_a_failed_row_and_later_steps_do_not_run_without_the_setup(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran = list[str]()

    def prepared(place: Place) -> Row:
        raise OSError(f"cannot open {place.path}")

    def later(_place: Place) -> Row:
        ran.append("later")
        return Row("later", True, "")

    monkeypatch.setattr(machine, "prepared", prepared)
    monkeypatch.setattr(machine, "STEPS", (prepared, later))
    assert machine.main() == 1 and ran == []
    shown = capsys.readouterr().out
    assert "不合格 | prepared" in shown and "OSError: cannot open ***" in shown and "2 件のうち 0 件" in shown
    monkeypatch.setattr(machine, "STEPS", (later, prepared))
    assert machine.main() == 1 and ran == ["later"]


def test_a_process_is_alive_until_it_ends() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    assert machine.alive(child.pid) is True
    child.kill()
    child.wait(timeout=10)
    assert machine.alive(child.pid) is False


def test_windows_is_asked_with_tasklist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "tasklist"
    script.write_text('#!/bin/sh\necho "$@" > "$0.asked"\necho \'python.exe  4321 Console\'\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert machine.listed_by_windows(4321) is True and machine.listed_by_windows(99) is False
    assert (tmp_path / "tasklist.asked").read_text(encoding="utf-8") == "/NH /FI PID eq 99\n"


def test_the_time_limit_step_fails_when_the_limit_does_not_work_or_a_child_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ends(*_arguments: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, "", "")

    def expires(*_arguments: object) -> subprocess.CompletedProcess[str]:
        (tmp_path / "pid.txt").write_text(str(os.getpid()), encoding="utf-8")
        raise subprocess.TimeoutExpired("x", 1.0)

    monkeypatch.setattr(tools, "guarded", ends)
    assert machine.limited(Place(tmp_path)) == Row(
        "5 時間の上限で、子のプロセスごと止める", False, "時間の上限が働かなかった"
    )
    monkeypatch.setattr(tools, "guarded", expires)
    left = machine.limited(Place(tmp_path))
    assert (left.ok, left.note) == (False, "子のプロセスが残っている")
