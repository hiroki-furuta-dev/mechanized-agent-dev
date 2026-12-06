import json

from lab import repo as lab
from mechanized_agent_dev import cli
from mechanized_agent_dev.model import Config, Context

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

GOOD_ENTRY = '{"date": "2026-01-31", "kind": "empty-test-run", "what": "テストが0件なのに通った", "check": "pytest"}\n'


def report(repo: lab.Repo, *args: str, allow: bool = False) -> tuple[int, dict]:
    proc = repo.mad("check", "--json", *args, extra_env={"MAD_ALLOW_PROTECTED": "1"} if allow else None)
    return proc.returncode, json.loads(proc.stdout)


def by_name(data: dict) -> dict[str, dict]:
    return {check["name"]: check for check in data["checks"]}


def test_clean_repository_passes_on_the_passed_test_count(bare: lab.Repo) -> None:
    code, data = report(bare)
    assert code == 0 and data["ok"] is True
    assert by_name(data)["pytest"]["count"] == 1
    assert by_name(data)["protected"]["count"] == 0


def test_entry_fails_when_no_check_examined_anything(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", "[tool.mad]\n")
    bare.must("git", "commit", "-q", "-am", "no language")
    code, data = report(bare)
    assert code == 1 and data["ok"] is False
    assert all(check["ok"] for check in data["checks"])
    assert data["notes"] == [cli.EMPTY]


def test_run_checks_fails_with_no_checks_selected(bare: lab.Repo) -> None:
    context = Context(bare.path, Config(None, ()), (), False, frozenset())
    ok, results, notes = cli.run_checks(context, {})
    assert ok is False and results == () and notes == (cli.EMPTY,)


def test_all_tests_skipped_fails_although_pytest_exits_zero(bare: lab.Repo) -> None:
    bare.write("tests/test_calc.py", SKIPPED)
    assert bare.run("uv", "run", "pytest", "-q").returncode == 0
    code, data = report(bare)
    assert code == 1
    assert by_name(data)["pytest"]["ok"] is False and by_name(data)["pytest"]["count"] == 0


def test_no_tests_collected_fails(bare: lab.Repo) -> None:
    (bare.path / "tests" / "test_calc.py").unlink()
    code, data = report(bare)
    assert code == 1 and by_name(data)["pytest"]["ok"] is False


def test_one_failing_test_fails_even_when_another_passes(bare: lab.Repo) -> None:
    bare.write("tests/test_more.py", FAILING)
    code, data = report(bare)
    assert code == 1
    assert by_name(data)["pytest"]["ok"] is False and by_name(data)["pytest"]["count"] == 1


def test_protected_path_in_worktree_fails(bare: lab.Repo) -> None:
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    code, data = report(bare)
    assert code == 1 and by_name(data)["protected"]["ok"] is False


def test_config_file_is_always_protected(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT + "\n")
    code, data = report(bare)
    assert code == 1 and by_name(data)["protected"]["ok"] is False


def test_protected_directory_entry_covers_files_below(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT.replace('[".pre-commit-config.yaml"]', '["guarded/"]'))
    bare.must("git", "commit", "-q", "-am", "guard a directory")
    bare.write("guarded/deep/file.txt", "x\n")
    bare.write("guarded.txt", "x\n")
    code, data = report(bare)
    messages = "\n".join(by_name(data)["protected"]["messages"])
    assert code == 1 and "guarded/deep/file.txt" in messages and "guarded.txt" not in messages


def test_override_lets_a_protected_change_pass(bare: lab.Repo) -> None:
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    code, data = report(bare, allow=True)
    assert code == 0 and by_name(data)["protected"]["ok"] is True


def test_unprotected_change_passes(bare: lab.Repo) -> None:
    bare.write("calc.py", lab.MODULE + "\n")
    code, data = report(bare)
    assert code == 0 and by_name(data)["protected"]["count"] == 1


def test_base_reads_the_branch_diff(bare: lab.Repo) -> None:
    bare.must("git", "switch", "-q", "-c", "work")
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    bare.must("git", "commit", "-q", "-am", "touch protected")
    code, data = report(bare, "--base", "main")
    assert code == 1 and by_name(data)["protected"]["ok"] is False
    assert report(bare)[0] == 0


def test_staged_reads_only_the_index(bare: lab.Repo) -> None:
    bare.write(".pre-commit-config.yaml", "repos: []\n")
    assert report(bare, "--staged")[0] == 0
    bare.stage(".pre-commit-config.yaml")
    assert report(bare, "--staged")[0] == 1


def test_ledger_accepts_a_well_formed_line(bare: lab.Repo) -> None:
    bare.write("ledger/errors.jsonl", GOOD_ENTRY)
    code, data = report(bare)
    assert code == 0 and by_name(data)["ledger"]["count"] == 1


def test_ledger_rejects_malformed_lines(bare: lab.Repo) -> None:
    bad = (
        "not json\n",
        '{"date": "2026-01-31", "kind": "x", "what": "y"}\n',
        GOOD_ENTRY.replace("2026-01-31", "1/31"),
        GOOD_ENTRY.replace("empty-test-run", "Empty Test"),
        GOOD_ENTRY.replace('"pytest"', '"no-such-check"'),
        GOOD_ENTRY + "\n",
    )
    for text in bad:
        bare.write("ledger/errors.jsonl", text)
        code, data = report(bare)
        assert code == 1 and by_name(data)["ledger"]["ok"] is False, text


def test_missing_ledger_fails(bare: lab.Repo) -> None:
    (bare.path / "ledger" / "errors.jsonl").unlink()
    code, data = report(bare)
    assert code == 1 and by_name(data)["ledger"]["ok"] is False


def test_unknown_config_key_is_a_usage_error(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT + 'skip = ["pytest"]\n')
    proc = bare.mad("check")
    assert proc.returncode == 2 and "skip" in proc.stderr


def test_unknown_language_is_a_usage_error(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT.replace('"python"', '"cobol"'))
    assert bare.mad("check").returncode == 2


def test_list_prints_the_check_names(bare: lab.Repo) -> None:
    assert bare.mad("list").stdout.split() == ["protected", "ledger", "pytest"]


def test_lab_repository_does_not_inherit_the_override(monkeypatch) -> None:
    monkeypatch.setenv("MAD_ALLOW_PROTECTED", "1")
    monkeypatch.setenv("GIT_INDEX_FILE", "/nonexistent")
    env = lab.clean_env()
    assert "MAD_ALLOW_PROTECTED" not in env and "GIT_INDEX_FILE" not in env
