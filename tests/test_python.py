import resource
from pathlib import Path

import pytest

from lab import population
from lab import repo as lab
from mechanized_agent_dev import checks, tools
from mechanized_agent_dev.checks import python_lint
from tests.test_entry import report

FAST_BUDGET_CPU_SECONDS = 5.0


def child_cpu_seconds() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


@pytest.mark.parametrize("case", population.CASES, ids=lambda case: case.name)
def test_each_case_fails_the_check_it_targets(tmp_path: Path, case: population.Case) -> None:
    repo = lab.create(tmp_path / "repo", hook_tool=None)
    population.apply(repo, case)
    code, data = report(repo)
    failed = {name for name, check in data.checks.items() if not check.ok}
    if case.check is None:
        assert code == 0 and failed == set()
        return
    assert code == 1 and case.check in failed
    assert not case.alone or failed == {case.check}
    assert all("直し方" in "\n".join(data.checks[name].messages) for name in failed)


def test_suppression_does_not_silence_the_fast_checks(bare: lab.Repo) -> None:
    bare.write("calc.py", population.SUPPRESSED_LINT)
    assert report(bare, "--fast")[1].checks["ruff"].ok is False
    bare.write("calc.py", population.SUPPRESSED_TYPE)
    assert report(bare, "--fast")[1].checks["types"].ok is False


def test_population_covers_every_python_check() -> None:
    targeted = {case.check for case in population.CASES if case.check is not None}
    assert targeted == set(checks.LANGUAGE["python"]) - {
        "pytest",
        "test-strength",
        "test-first",
        "test-settings",
        "mutation",
    }
    assert sum(1 for case in population.CASES if case.check is None) >= 3


def test_fast_runs_only_the_fast_checks_within_the_budget(bare: lab.Repo) -> None:
    bare.mad("check", "--fast")
    started = child_cpu_seconds()
    code, data = report(bare, "--fast")
    used = child_cpu_seconds() - started
    assert code == 0 and set(data.checks) == set(checks.FAST)
    assert 0 < used < FAST_BUDGET_CPU_SECONDS


def test_fast_reports_a_type_error(bare: lab.Repo) -> None:
    bare.write("calc.py", population.WRONG_TYPE)
    code, data = report(bare, "--fast")
    assert code == 1 and data.checks["types"].ok is False


def test_format_command_fixes_what_the_format_check_reports(bare: lab.Repo) -> None:
    bare.write("calc.py", population.UNFORMATTED)
    assert report(bare)[1].checks["ruff-format"].ok is False
    assert bare.mad("format").returncode == 0
    assert report(bare)[1].checks["ruff-format"].ok is True


def test_ignored_files_are_not_examined(bare: lab.Repo) -> None:
    bare.write(".gitignore", "scratch/\n")
    bare.write("scratch/notes.py", population.COMMENT)
    assert report(bare)[1].checks["comments"].ok is True


BROKEN_CONFIGS = (
    "",
    "[tool.mad\n",
    "[tool.other]\n",
    '[tool.mad]\nlanguages = "python"\n',
    "[tool.mad]\nlanguage = 3\n",
    '[tool.mad]\nprotected = "uv.lock"\n',
    '[tool.mad]\nlanguage = "cobol"\n',
)


@pytest.mark.parametrize("text", BROKEN_CONFIGS)
def test_every_usage_error_says_how_to_fix_it(bare: lab.Repo, text: str) -> None:
    bare.write("pyproject.toml", text)
    proc = bare.mad("check")
    assert proc.returncode == 2 and "直し方" in proc.stderr


def test_missing_config_and_unknown_base_say_how_to_fix_it(bare: lab.Repo) -> None:
    unknown = bare.mad("check", "--base", "no-such-branch")
    assert unknown.returncode == 2 and "直し方" in unknown.stderr
    (bare.path / "pyproject.toml").unlink()
    missing = bare.mad("check")
    assert missing.returncode == 2 and "直し方" in missing.stderr


def test_count_that_cannot_be_read_from_the_tool_output_fails() -> None:
    assert python_lint.judge("ruff", "直し方", 3, 0, None, "").ok is False
    assert python_lint.judge("ruff", "直し方", 3, 0, 2, "").ok is False
    passed = python_lint.judge("ruff", "直し方", 3, 0, 3, "")
    assert passed.ok is True and passed.count == 3
    assert "直し方" in (tools.shortfall("ruff", 3, None) or "") and tools.shortfall("ruff", 3, 3) is None
