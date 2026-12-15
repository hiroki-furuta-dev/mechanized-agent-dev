from dataclasses import dataclass
from pathlib import Path

import pytest

from lab import repo as lab
from mechanized_agent_dev import cli, gitio, tools
from mechanized_agent_dev.model import Result

SEEN = """\
import os

NAMES = NAMES_OF_A_HOOK


def test_no_repository_variable_is_seen() -> None:
    assert [name for name in NAMES if name in os.environ] == []
    assert os.environ["GIT_AUTHOR_NAME"] == "kept"
"""


@dataclass
class Failing:
    message: str

    def __call__(self, *_: object) -> tuple[bool, tuple[Result, ...], tuple[str, ...]]:
        raise gitio.GitError(self.message)


def test_the_tests_do_not_get_the_repository_variables_of_a_hook(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in tools.REPOSITORY_VARIABLES:
        monkeypatch.setenv(name, "from-a-hook")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "kept")
    bare.write("tests/test_seen.py", SEEN.replace("NAMES_OF_A_HOOK", repr(sorted(tools.REPOSITORY_VARIABLES))))
    proc = tools.pytest(bare.path)
    assert proc.returncode == 0, proc.stdout
    assert "2 passed" in proc.stdout


def test_a_failed_file_listing_is_an_error_not_an_empty_list(
    bare: lab.Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    with pytest.raises(gitio.GitError, match="git ls-files が失敗した"):
        tools.files(outside)
    assert "calc.py" in tools.files(bare.path)


def test_a_git_failure_during_the_checks_stops_with_the_message(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(bare.path)
    monkeypatch.setattr(cli, "run_checks", Failing("git が壊れた"))
    assert cli.main(["check"]) == 2
    assert "git が壊れた" in capsys.readouterr().err


def test_files_are_listed_by_pattern(bare: lab.Repo) -> None:
    listed = tools.files(bare.path, "*.py")
    assert "calc.py" in listed
    assert "pyproject.toml" not in listed
