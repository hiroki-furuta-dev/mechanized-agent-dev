import ast
import resource
from pathlib import Path

import pytest

from lab import population
from lab import repo as lab
from mechanized_agent_dev import checks, tools
from mechanized_agent_dev.checks import python_lint, python_types
from tests.test_entry import report

FAST_BUDGET_CPU_SECONDS = 5.0


def child_cpu_seconds() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


@pytest.mark.parametrize("case", population.CASES, ids=[case.name for case in population.CASES])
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
    assert targeted == set(checks.PYTHON.checks()) - {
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
    assert code == 0 and set(data.checks) == set(checks.fast_names())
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


RECEIVING = """\
def load(text: str) -> object:
    kept: object = decode(text)
    typed: int = decode(text)

    def inner() -> int:
        return decode(typed)

    return decode(kept)


def count(text: str) -> int:
    名前: object = decode(text)
    return decode(名前)
"""


def test_any_is_received_only_by_an_object_variable_or_an_object_return() -> None:
    assert python_types.sinks(RECEIVING) == frozenset(
        {(1, 4, 1, 8), (1, 19, 1, 31), (7, 11, 7, 23), (11, 4, 11, 6), (11, 17, 11, 29)}
    )
    assert python_types.sinks("def broken(:\n") == frozenset()
    assert python_types.span(ast.Name(id="x", lineno=1, col_offset=2), ["  x"]) == (0, 2, 0, 0)
    assert python_types.sinks("def load() -> object:\n    return decode(\n        1\n    )\n") == frozenset(
        {(1, 11, 3, 5)}
    )


def test_only_an_any_finding_at_a_receiving_place_is_dropped(tmp_path: Path) -> None:
    source = tmp_path / "calc.py"
    source.write_text(RECEIVING, encoding="utf-8")
    at_sink = {"line": 1, "character": 19}, {"line": 1, "character": 31}
    elsewhere = {"line": 2, "character": 17}, {"line": 2, "character": 29}

    def finding(rule: str, place: tuple[dict[str, int], dict[str, int]], name: Path = source) -> dict[str, object]:
        return {"file": str(name), "rule": rule, "range": {"start": place[0], "end": place[1]}}

    known: dict[str, frozenset[python_types.Span]] = {}
    assert python_types.received(finding("reportAny", at_sink), known) is True
    assert python_types.received(finding("reportAny", elsewhere), known) is False
    assert python_types.received(finding("reportReturnType", at_sink), known) is False
    assert python_types.received(finding("reportAny", at_sink, tmp_path / "missing.py"), known) is False
    assert python_types.received({"file": str(source), "rule": "reportAny"}, known) is False
    for missing in ("line", "character"):
        for end in (0, 1):
            broken = finding("reportAny", at_sink)
            broken["range"] = {
                name: {key: value for key, value in place.items() if (key, index) != (missing, end)}
                for index, (name, place) in enumerate(zip(("start", "end"), at_sink, strict=True))
            }
            assert python_types.placed(broken) is None
    assert python_types.placed(finding("reportAny", at_sink)) == (1, 19, 1, 31)


def test_an_any_finding_is_reported_with_its_place_and_its_rule(bare: lab.Repo) -> None:
    bare.write("calc.py", population.ANY_RETURNED)
    messages = report(bare, "--fast")[1].checks["types"].messages
    assert [line for line in messages if line.startswith("calc.py:9:12 - error: ") and line.endswith("(reportAny)")]
