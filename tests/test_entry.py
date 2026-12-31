import itertools
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from lab import repo as lab
from mechanized_agent_dev import boundary, cli, lessons, stop, tools
from mechanized_agent_dev.model import Check, Config, Context, Result

SKIPPED = """\
import pytest


@pytest.mark.skip
def test_add() -> None:
    assert True
"""

FAILING = """\
from calc import add


def test_add() -> None:
    assert add(2, 3) == 6
"""

GOOD_ENTRY = '{"date": "2026-01-31", "kind": "empty-test-run", "what": "テストが0件なのに通った", "check": null}\n'


@dataclass(frozen=True)
class View:
    ok: bool
    count: int
    messages: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    ok: bool
    notes: list[str]
    checks: dict[str, View]


def view(raw: object) -> tuple[str, View]:
    item = boundary.table(raw) or {}
    count, messages = item.get("count"), boundary.items(item.get("messages"))
    assert isinstance(count, int) and messages is not None
    return str(item.get("name")), View(item.get("ok") is True, count, tuple(str(message) for message in messages))


def report(repo: lab.Repo, *args: str, allow: bool = False, weaken: bool = False) -> tuple[int, Report]:
    variables = ({"MAD_ALLOW_PROTECTED": "1"} if allow else {}) | ({"MAD_ALLOW_WEAKENING": "1"} if weaken else {})
    proc = repo.mad("check", "--json", *args, extra_env=variables)
    data = boundary.table(boundary.json_value(proc.stdout)) or {}
    checks, notes = boundary.items(data.get("checks")), boundary.strings(data.get("notes"))
    assert checks is not None and notes is not None
    return proc.returncode, Report(data.get("ok") is True, list(notes), dict(view(raw) for raw in checks))


def test_clean_repository_passes_on_the_passed_test_count(bare: lab.Repo) -> None:
    code, data = report(bare)
    assert code == 0 and data.ok is True
    assert data.checks["pytest"].count == 1
    assert data.checks["protected"].count == 0


def test_entry_fails_when_no_check_examined_anything(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", "[tool.mad]\n")
    bare.must("git", "commit", "-q", "-am", "no language")
    code, data = report(bare)
    assert code == 1 and data.ok is False
    assert all(check.ok for check in data.checks.values())
    assert data.notes == [cli.EMPTY]


def test_run_checks_fails_with_no_checks_selected(bare: lab.Repo) -> None:
    context = Context(bare.path, Config(None, ()), (), False, frozenset())
    ok, results, notes = cli.run_checks(context, {})
    assert ok is False and results == () and notes == (cli.EMPTY,)


def test_all_tests_skipped_fails_although_pytest_exits_zero(bare: lab.Repo) -> None:
    bare.write("tests/test_calc.py", SKIPPED)
    assert bare.run("uv", "run", "pytest", "-q").returncode == 0
    code, data = report(bare)
    assert code == 1
    assert data.checks["pytest"].ok is False and data.checks["pytest"].count == 0


def test_no_tests_collected_fails(bare: lab.Repo) -> None:
    (bare.path / "tests" / "test_calc.py").unlink()
    code, data = report(bare)
    assert code == 1 and data.checks["pytest"].ok is False


def test_one_failing_test_fails_even_when_another_passes(bare: lab.Repo) -> None:
    bare.write("tests/test_more.py", FAILING)
    code, data = report(bare)
    assert code == 1
    assert data.checks["pytest"].ok is False and data.checks["pytest"].count == 1


def test_protected_path_in_worktree_fails(bare: lab.Repo) -> None:
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    code, data = report(bare)
    assert code == 1 and data.checks["protected"].ok is False


def test_config_file_is_always_protected(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT + "\n")
    code, data = report(bare)
    assert code == 1 and data.checks["protected"].ok is False


def test_protected_directory_entry_covers_files_below(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT.replace('[".pre-commit-config.yaml", ".claude/"]', '["guarded/"]'))
    bare.must("git", "commit", "-q", "-am", "guard a directory")
    bare.write("guarded/deep/file.txt", "x\n")
    bare.write("guarded.txt", "x\n")
    code, data = report(bare)
    messages = "\n".join(data.checks["protected"].messages)
    assert code == 1 and "guarded/deep/file.txt" in messages and "guarded.txt" not in messages


def test_override_lets_a_protected_change_pass(bare: lab.Repo) -> None:
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    code, data = report(bare, allow=True)
    assert code == 0 and data.checks["protected"].ok is True


def test_override_for_protected_changes_does_not_let_a_weaker_test_pass(bare: lab.Repo) -> None:
    bare.write("tests/test_calc.py", lab.TEST.replace("    assert add(2, 3) == 5", "    add(2, 3)"))
    code, data = report(bare, allow=True)
    assert code == 1 and data.checks["test-strength"].ok is False


def test_override_for_weakening_lets_a_weaker_test_pass_but_not_a_protected_change(bare: lab.Repo) -> None:
    bare.write("tests/test_calc.py", lab.TEST.replace("    assert add(2, 3) == 5", "    add(2, 3)"))
    code, data = report(bare, weaken=True)
    assert code == 0 and data.checks["test-strength"].ok is True
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    code, data = report(bare, weaken=True)
    assert code == 1 and data.checks["protected"].ok is False


def test_unprotected_change_passes(bare: lab.Repo) -> None:
    bare.write("calc.py", lab.MODULE.replace("left + right", "right + left"))
    code, data = report(bare)
    assert code == 0 and data.checks["protected"].count == 1


def test_base_reads_the_branch_diff(bare: lab.Repo) -> None:
    bare.must("git", "switch", "-q", "-c", "work")
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    bare.must("git", "commit", "-q", "-am", "touch protected")
    code, data = report(bare, "--base", "main")
    assert code == 1 and data.checks["protected"].ok is False
    assert report(bare)[0] == 0


def test_staged_refuses_to_start_while_unstaged_changes_remain(bare: lab.Repo) -> None:
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    refused = bare.mad("check", "--staged")
    assert refused.returncode == 2 and "直し方" in refused.stderr
    bare.stage(".pre-commit-config.yaml")
    assert report(bare, "--staged")[0] == 1


def test_staged_check_does_not_pass_on_a_fix_left_in_the_worktree(bare: lab.Repo) -> None:
    clean = (bare.path / "calc.py").read_text(encoding="utf-8")
    bare.write("calc.py", clean + "\n\n# あとで直す\n")
    bare.stage("calc.py")
    bare.write("calc.py", clean)
    assert bare.mad("check", "--staged").returncode == 2


def test_ledger_accepts_a_well_formed_line(bare: lab.Repo) -> None:
    bare.write("ledger/errors.jsonl", GOOD_ENTRY)
    code, data = report(bare)
    assert code == 0 and data.checks["ledger"].count == 1


def test_ledger_rejects_malformed_lines(bare: lab.Repo) -> None:
    bad = (
        "not json\n",
        '{"date": "2026-01-31", "kind": "x", "what": "y"}\n',
        GOOD_ENTRY.replace("2026-01-31", "1/31"),
        GOOD_ENTRY.replace("empty-test-run", "Empty Test"),
        GOOD_ENTRY.replace("null", '"no-such-check"'),
        GOOD_ENTRY.replace("null", '"pytest"'),
        GOOD_ENTRY.replace("null}", 'null, "example": "ledger/examples/x.py"}'),
        GOOD_ENTRY + GOOD_ENTRY,
        GOOD_ENTRY + "\n",
    )
    for text in bad:
        bare.write("ledger/errors.jsonl", text)
        code, data = report(bare)
        assert code == 1 and data.checks["ledger"].ok is False, text


def test_missing_ledger_fails(bare: lab.Repo) -> None:
    (bare.path / "ledger" / "errors.jsonl").unlink()
    code, data = report(bare)
    assert code == 1 and data.checks["ledger"].ok is False


def test_unknown_config_key_is_a_usage_error(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT + 'skip = ["pytest"]\n')
    proc = bare.mad("check")
    assert proc.returncode == 2 and "skip" in proc.stderr


def test_unknown_language_is_a_usage_error(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT.replace('"python"', '"cobol"'))
    assert bare.mad("check").returncode == 2


def test_list_prints_the_check_names(bare: lab.Repo) -> None:
    assert bare.mad("list").stdout.split() == [
        "protected",
        "ledger",
        "notes",
        "agent-settings",
        "lessons",
        "language-scope",
        "remote",
        "secrets",
        "glossary",
        "ruff-format",
        "ruff",
        "types",
        "comments",
        "test-strength",
        "test-settings",
        "pytest",
        "test-first",
        "mutation",
    ]


def test_lab_repository_does_not_inherit_the_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAD_ALLOW_PROTECTED", "1")
    monkeypatch.setenv("GIT_INDEX_FILE", "/nonexistent")
    env = lab.clean_env()
    assert "MAD_ALLOW_PROTECTED" not in env and "GIT_INDEX_FILE" not in env


def test_ledger_add_appends_one_line_and_asks_for_a_check_on_the_second(bare: lab.Repo) -> None:
    first = bare.mad("ledger", "add", "debug-print", "print が残った")
    assert first.returncode == 0 and "checks/" not in first.stdout
    second = bare.mad("ledger", "add", "debug-print", "また print が残った")
    assert second.returncode == 0 and "checks/" in second.stdout
    lines = (bare.path / "ledger" / "errors.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and all('"check": null' in line for line in lines)
    listed = bare.mad("ledger", "list").stdout
    assert "debug-print 2件 検査: なし" in listed
    code, data = report(bare)
    assert code == 1 and data.checks["ledger"].ok is False


def test_ledger_add_rejects_a_malformed_kind(bare: lab.Repo) -> None:
    proc = bare.mad("ledger", "add", "Debug Print", "x")
    assert proc.returncode == 2 and "直し方" in proc.stderr
    assert (bare.path / "ledger" / "errors.jsonl").read_text(encoding="utf-8") == ""


def test_project_check_runs_and_its_name_must_not_clash(bare: lab.Repo) -> None:
    bare.write("checks/always_fails.py", "import sys\n\nprint(len(sys.argv))\nsys.exit(1)\n")
    code, data = report(bare)
    assert code == 1 and data.checks["always-fails"].ok is False
    assert bare.mad("list").stdout.split()[-1] == "always-fails"
    bare.write("checks/pytest.py", "import sys\n\nsys.exit(0)\n")
    proc = bare.mad("check")
    assert proc.returncode == 2 and "pytest" in proc.stderr


def test_handoff_tokens_must_be_a_positive_integer(bare: lab.Repo) -> None:
    for value in ("0", '"many"', "true"):
        bare.write("pyproject.toml", lab.PYPROJECT + f"handoff_tokens = {value}\n")
        proc = bare.mad("check")
        assert proc.returncode == 2 and "handoff_tokens" in proc.stderr, value


def test_lessons_command_prints_only_the_matching_lesson(bare: lab.Repo) -> None:
    bare.write("lessons/a.md", "pattern: ERR_ALPHA_FAILED\n\nA の回復の手順\n")
    bare.write("lessons/b.md", "pattern: ERR_BRAVO_FAILED\n\nB の回復の手順\n")
    matched = bare.mad("lessons", stdin="x ERR_BRAVO_FAILED y")
    assert matched.returncode == 0 and "B の回復の手順" in matched.stdout and "A の回復の手順" not in matched.stdout
    assert bare.mad("lessons", stdin="ERR_CHARLIE_FAILED").stdout == ""
    assert '"lessons": ["b"]' in (bare.path / ".git" / "mad-lessons-shown.jsonl").read_text(encoding="utf-8")


def test_a_long_text_is_matched_at_its_start_and_its_end_only(bare: lab.Repo) -> None:
    limit = lessons.TEXT_LIMIT
    assert lessons.windows("a" * limit) == ("a" * limit,)
    assert lessons.windows("a" * limit + "b") == ("a" * limit, "a" * (limit - 1) + "b")
    bare.write("lessons/a.md", "pattern: ERR_ALPHA_FAILED\n\nA の回復の手順\n")
    filler = "x" * (limit + 1)
    assert [found.name for found in lessons.match(bare.path, f"ERR_ALPHA_FAILED {filler}")] == ["a"]
    assert [found.name for found in lessons.match(bare.path, f"{filler} ERR_ALPHA_FAILED")] == ["a"]
    assert lessons.match(bare.path, f"{filler} ERR_ALPHA_FAILED {filler}") == []


def test_tool_that_cannot_start_reports_what_the_interpreter_said(bare: lab.Repo) -> None:
    code, lines = tools.module(bare.path, "no_such_module_for_this_test")
    assert code != 0 and any("No module named" in line for line in lines)


def test_ledger_add_shows_the_recorded_kinds_and_asks_to_reuse_a_name(bare: lab.Repo) -> None:
    first = bare.mad("ledger", "add", "debug-print", "print が残った")
    assert first.returncode == 0 and "記録済みのほかの類型" not in first.stdout
    second = bare.mad("ledger", "add", "leftover-print", "print がまた残った")
    assert "記録済みのほかの類型: debug-print(1件)" in second.stdout
    assert "同じ名前を使う" in second.stdout and "直し方" in second.stdout
    third = bare.mad("ledger", "add", "debug-print", "print が残った")
    assert "leftover-print(1件)" in third.stdout and "同じ名前を使う" not in third.stdout


def test_instruction_file_keeps_to_four_lines_and_leaves_the_naming_rule_to_the_command() -> None:
    lines = (lab.TEMPLATE_ROOT / "AGENTS.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4 and "mad ledger add" in lines[3] and "ledger list" not in lines[3]


def test_the_ledger_is_handed_to_the_reviewer_only_when_it_changed(tmp_path: Path) -> None:
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / "errors.jsonl").write_text("記録した1行\n", encoding="utf-8")
    assert stop.ledger_part(tmp_path, ("calc.py",)) == ""
    assert stop.ledger_part(tmp_path, ("calc.py", "ledger/errors.jsonl")) == f"\n{stop.LEDGER_HEADING}\n\n記録した1行\n"


def test_checks_that_take_a_second_or_more_are_listed_longest_first(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter([0.0, 2.4, 10.0, 10.9, 20.0, 632.0, 700.0, 701.0, 800.0, 800.0])

    def tick() -> float:
        return next(clock)

    def named(name: str, count: int) -> Check:
        def run(_context: Context) -> Result:
            return Result(name, True, count)

        return run

    monkeypatch.setattr(time, "monotonic", tick)
    context = Context(bare.path, Config(None, ()), (), False, frozenset())
    selected = {"a": named("types", 3), "b": named("ruff", 3), "c": named("pytest", 5), "d": named("notes", 0)}
    spent = list[tuple[str, float]]()
    ok, results, notes = cli.run_checks(context, selected, spent)
    assert ok is True and [result.name for result in results] == ["types", "ruff", "pytest", "notes"]
    assert notes == () and [name for name, _seconds in spent] == ["types", "ruff", "pytest", "notes"]
    line = f"{cli.SLOW_LABEL}: pytest 612秒、types 2秒、notes 1秒"
    assert cli.slowest(spent) == (line,)
    assert "合格" not in line and not line.startswith(("ok ", "NG "))
    assert cli.slowest([("a", 0.99), ("b", 0.2)]) == () and cli.SLOW_SECONDS == 1.0
    assert cli.slowest([("a", 1.0)]) == (f"{cli.SLOW_LABEL}: a 1秒",)
    assert cli.run_checks(context, {"a": named("ruff", 1)}) == (True, (Result("ruff", True, 1),), ())


def test_the_times_go_to_the_error_stream_and_leave_the_result_as_it_was(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def still() -> float:
        return 0.0

    steps = itertools.count(0.0, 5.0)

    def tick() -> float:
        return next(steps)

    monkeypatch.chdir(bare.path)
    monkeypatch.setattr(time, "monotonic", still)
    assert cli.main(["check", "--fast"]) == 0
    quick = capsys.readouterr()
    monkeypatch.setattr(time, "monotonic", tick)
    assert cli.main(["check", "--fast"]) == 0
    slow = capsys.readouterr()
    names = [line.split()[1] for line in quick.out.splitlines() if line.startswith("ok ")]
    assert slow.out == quick.out and quick.out.endswith("合格\n") and quick.err == "" and len(names) >= 2
    assert slow.err == f"{cli.SLOW_LABEL}: " + "、".join(f"{name} 5秒" for name in names) + "\n"
