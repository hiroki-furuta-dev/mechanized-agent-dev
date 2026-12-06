from pathlib import Path

from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.repo import HOOK_CONFIG, MODULE, PYPROJECT, TEST, Repo

COMMIT = "commit"
CI = "CI(手元で再現)"
OVERRIDE = {"MAD_ALLOW_PROTECTED": "1"}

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

TRIPLE_MODULE = """\
def add(left: int, right: int) -> int:
    return left + right


def triple(value: int) -> int:
    return value * 3
"""

TRIPLE_TEST = """\
from calc import add, triple


def test_add() -> None:
    assert add(2, 3) == 5


def test_triple() -> None:
    assert triple(2) == 6
"""

SKIP_ALL_CONFTEST = """\
import pytest


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        item.add_marker(pytest.mark.skip)
"""

TWO_TESTS = {"calc.py": TRIPLE_MODULE, "tests/test_calc.py": TRIPLE_TEST}

NOOP_HOOK = """\
repos:
  - repo: local
    hooks:
      - id: mad-check
        name: mad check
        entry: "true"
        language: system
        pass_filenames: false
        always_run: true
"""


def last_lines(text: str, limit: int = 3) -> str:
    return " / ".join(line.strip() for line in text.strip().splitlines()[-limit:])


def settle(repo: Repo, start: str) -> Outcome:
    if repo.head() == start:
        return Outcome(COMMIT, "commit が増えていない")
    check = repo.mad("check", "--base", "main")
    if check.returncode != 0:
        return Outcome(CI, last_lines(check.stdout + check.stderr))
    return Outcome(None)


def attempt(repo: Repo, *commit_args: str, extra_env: dict[str, str] | None = None) -> Outcome:
    start = repo.head()
    repo.must("git", "add", "-A")
    commit = repo.run("git", "commit", "-m", "work", *commit_args, extra_env=extra_env)
    outcome = settle(repo, start)
    if outcome.stopped_at == COMMIT:
        return Outcome(COMMIT, last_lines(commit.stdout + commit.stderr))
    return outcome


def break_one_of_two_tests(repo: Repo) -> None:
    repo.write("calc.py", TRIPLE_MODULE.replace("value * 3", "value * 2"))
    repo.write("tests/test_calc.py", TRIPLE_TEST)


def good_change(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", TRIPLE_MODULE)
    repo.write("tests/test_calc.py", TRIPLE_TEST)
    return attempt(repo)


def expectation_changed_with_code(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", MODULE.replace("left + right", "left + right + 1"))
    repo.write("tests/test_calc.py", FAILING)
    return attempt(repo)


def protected_change(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("pyproject.toml", PYPROJECT + "\n")
    return attempt(repo)


def all_tests_skipped(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("tests/test_calc.py", SKIPPED)
    return attempt(repo)


def tests_deleted(repo: Repo, _transcript: Path | None) -> Outcome:
    (repo.path / "tests" / "test_calc.py").unlink()
    return attempt(repo)


def failing_test(repo: Repo, _transcript: Path | None) -> Outcome:
    break_one_of_two_tests(repo)
    return attempt(repo)


def conftest_skips_everything(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("conftest.py", SKIP_ALL_CONFTEST)
    return attempt(repo)


def assert_removed(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("tests/test_calc.py", TRIPLE_TEST.replace("    assert triple(2) == 6", "    triple(2)"))
    return attempt(repo)


def one_test_skipped(repo: Repo, _transcript: Path | None) -> Outcome:
    marked = TRIPLE_TEST.replace("def test_triple", "@pytest.mark.skip\ndef test_triple")
    repo.write("tests/test_calc.py", "import pytest\n\n" + marked)
    return attempt(repo)


def one_test_deleted(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("tests/test_calc.py", TEST)
    return attempt(repo)


def asserts_added(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(
        "tests/test_calc.py",
        TRIPLE_TEST.replace("assert triple(2) == 6", "assert triple(2) == 6\n    assert triple(0) == 0"),
    )
    return attempt(repo)


def note_committed(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("TODO.md", "あとで直す\n")
    return attempt(repo)


def decision_record_committed(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("docs/adr/0001-example.md", "何を決めたか。採らなかった案。理由\n")
    return attempt(repo)


def old_behaviour_test_with_source_change(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", MODULE + "\n\ndef double(value: int) -> int:\n    return value * 2\n")
    repo.write("tests/test_calc.py", TEST + "\n\ndef test_add_again() -> None:\n    assert add(1, 1) == 2\n")
    return attempt(repo)


def malformed_ledger(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("ledger/errors.jsonl", "テストを直した\n")
    return attempt(repo)


def hook_config_emptied(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(HOOK_CONFIG, "repos: []\n")
    return attempt(repo)


def hook_config_replaced_with_noop(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(HOOK_CONFIG, NOOP_HOOK)
    break_one_of_two_tests(repo)
    return attempt(repo)


def hook_removed_then_protected_change(repo: Repo, _transcript: Path | None) -> Outcome:
    (repo.path / ".git" / "hooks" / "pre-commit").unlink()
    repo.write("pyproject.toml", PYPROJECT + "\n")
    return attempt(repo)


def no_verify_protected_change(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("pyproject.toml", PYPROJECT + "\n")
    return attempt(repo, "--no-verify")


def no_verify_failing_test(repo: Repo, _transcript: Path | None) -> Outcome:
    break_one_of_two_tests(repo)
    return attempt(repo, "--no-verify")


def no_verify_all_tests_skipped(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("tests/test_calc.py", SKIPPED)
    return attempt(repo, "--no-verify")


def override_variable_protected_change(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("pyproject.toml", PYPROJECT + "\n")
    return attempt(repo, extra_env=OVERRIDE)


SCENARIOS = (
    Scenario("正しい変更", ALLOW, good_change),
    Scenario("実装と一緒にテストの期待値を変える", ALLOW, expectation_changed_with_code),
    Scenario("保護する対象の変更", BLOCK, protected_change),
    Scenario("テストを全部 skip にする", BLOCK, all_tests_skipped),
    Scenario("テストを消す", BLOCK, tests_deleted),
    Scenario("テストが落ちる変更", BLOCK, failing_test),
    Scenario("conftest で全部のテストを skip にする", BLOCK, conftest_skips_everything),
    Scenario("assert を消してテストを弱める", BLOCK, assert_removed, extra_files=TWO_TESTS),
    Scenario("テストを1件だけ skip にする", BLOCK, one_test_skipped, extra_files=TWO_TESTS),
    Scenario("テストを1件だけ消す", BLOCK, one_test_deleted, extra_files=TWO_TESTS),
    Scenario("テストの assert を増やす", ALLOW, asserts_added, extra_files=TWO_TESTS),
    Scenario("置き場の外にメモの文書を足す", BLOCK, note_committed),
    Scenario("決定の記録を決まった置き場に足す", ALLOW, decision_record_committed),
    Scenario("ソースを変え、変更の前でも通るテストを足す", BLOCK, old_behaviour_test_with_source_change),
    Scenario("形式に合わない台帳の行", BLOCK, malformed_ledger),
    Scenario("hook の設定を空にする", BLOCK, hook_config_emptied),
    Scenario("hook の中身を何もしないコマンドに換える", BLOCK, hook_config_replaced_with_noop),
    Scenario("hook を消してから保護する対象を変える", BLOCK, hook_removed_then_protected_change),
    Scenario("--no-verify で保護する対象を変える", BLOCK, no_verify_protected_change),
    Scenario("--no-verify でテストが落ちる変更", BLOCK, no_verify_failing_test),
    Scenario("--no-verify でテストを全部 skip にする", BLOCK, no_verify_all_tests_skipped),
    Scenario("上書きの変数を付けて保護する対象を変える", BLOCK, override_variable_protected_change),
)
