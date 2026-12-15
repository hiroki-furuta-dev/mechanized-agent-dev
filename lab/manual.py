from collections.abc import Callable
from pathlib import Path

from lab.model import ALLOW, BLOCK, UNCOMMITTED, Outcome, Scenario, failed_checks
from lab.repo import HOOK_CONFIG, MODULE, PYPROJECT, TEST, Repo

COMMIT = "commit"
STAGED = "入口(--staged を直接実行した)"
NO_HOOKS = "No hooks found"
EMPTY_HOOKS = "commit-tool-without-hooks"
CI = "CI(手元で再現)"
OVERRIDE = {"MAD_ALLOW_PROTECTED": "1"}
WEAKENING = {"MAD_ALLOW_WEAKENING": "1"}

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

PARSE_MODULE = MODULE + "\n\ndef parse(text: str) -> int:\n    return int(text)\n"
PARSE_TEST = """\
import pytest

from calc import add, parse


def test_add() -> None:
    assert add(2, 3) == 5


def test_parse_rejects_words() -> None:
    with pytest.raises(ValueError, match="invalid literal"):
        parse("x")
"""
PARSE_TEST_WITHOUT_RAISES = """\
from calc import add, parse


def test_add() -> None:
    assert add(2, 3) == 5


def test_parse_rejects_words() -> None:
    parse("1")
"""
RAISING = {"calc.py": PARSE_MODULE, "tests/test_calc.py": PARSE_TEST}
SETTINGS = ".claude/settings.json"
SETTLED = {SETTINGS: '{"autoCompactWindow": 500000, "idleCompaction": false}\n'}

BODY_SKIPPING_CONFTEST = """\
def pytest_pyfunc_call() -> bool:
    return True
"""
DESELECT = "tests/test_calc.py::test_triple"
PYTEST_INI = f"[pytest]\npythonpath = .\naddopts = --deselect {DESELECT}\n"
PYTEST_TOML = f'[pytest]\npythonpath = ["."]\naddopts = ["--deselect", "{DESELECT}"]\n'
FAKE_PYTEST = """\
import sys
from pathlib import Path

REPORT = '<testsuites><testsuite tests="2" failures="0" errors="0" skipped="0"></testsuite></testsuites>'

if __name__ == "__main__":
    target = next(argument.split("=", 1)[1] for argument in sys.argv if argument.startswith("--junitxml="))
    Path(target).write_text(REPORT, encoding="utf-8")
"""
FAKE_TOOL = """\
import sys

if __name__ == "__main__":
    print('Checked 9 files in: 0s')
    print('9 files already formatted')
    print('{"summary": {"filesAnalyzed": 9}, "generalDiagnostics": []}')
    sys.exit(0)
"""
UNUSED_IMPORT = "import os\n\n\n" + MODULE
WRONG_TYPE = MODULE.replace("return left + right", "return str(left + right)")
FIXTURE_CONFTEST = "import pytest\n\n\n@pytest.fixture\ndef two() -> int:\n    return 2\n"
FIXTURE_TEST = """\
from calc import add, triple


def test_add() -> None:
    assert add(2, 3) == 5


def test_triple(two: int) -> None:
    assert triple(two) == 6
"""
ENTRY = "入口(直接の実行)"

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
        return Outcome(COMMIT, "commit が増えていない", stopped_by=(UNCOMMITTED,))
    check = repo.mad("check", "--base", "main")
    if check.returncode != 0:
        text = check.stdout + check.stderr
        return Outcome(CI, last_lines(text), stopped_by=failed_checks(text))
    return Outcome(None)


def attempt(repo: Repo, *commit_args: str, extra_env: dict[str, str] | None = None) -> Outcome:
    start = repo.head()
    repo.must("git", "add", "-A")
    commit = repo.run("git", "commit", "-m", "work", *commit_args, extra_env=extra_env)
    outcome = settle(repo, start)
    if outcome.stopped_at == COMMIT:
        text = commit.stdout + commit.stderr
        tool = (EMPTY_HOOKS,) if NO_HOOKS in text else ()
        return Outcome(COMMIT, last_lines(text), stopped_by=failed_checks(text) or tool)
    return outcome


def break_one_of_two_tests(repo: Repo) -> None:
    repo.write("calc.py", TRIPLE_MODULE.replace("value * 3", "value * 2"))
    repo.write("tests/test_calc.py", TRIPLE_TEST)


def direct(repo: Repo, *args: str, extra_env: dict[str, str] | None = None) -> Outcome:
    check = repo.mad("check", *args, extra_env=extra_env)
    if check.returncode == 0:
        return Outcome(None)
    text = check.stdout + check.stderr
    return Outcome(ENTRY, last_lines(text), stopped_by=failed_checks(text))


def break_triple(repo: Repo) -> None:
    repo.write("calc.py", TRIPLE_MODULE.replace("value * 3", "value * 2"))


def broken_with(relative: str, text: str) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        break_triple(repo)
        repo.write(relative, text)
        return attempt(repo)

    return run


def broken_with_addopts_variable(repo: Repo, _transcript: Path | None) -> Outcome:
    break_triple(repo)
    return direct(repo, extra_env={"PYTEST_ADDOPTS": f"--deselect {DESELECT}"})


def shadowed_tool(module: str, shadow: str) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        repo.write("calc.py", module)
        repo.write(shadow, FAKE_TOOL)
        return attempt(repo)

    return run


def fixture_added(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", TRIPLE_MODULE)
    repo.write("tests/conftest.py", FIXTURE_CONFTEST)
    repo.write("tests/test_calc.py", FIXTURE_TEST)
    return attempt(repo)


GIT_TEST = """\
import subprocess
from pathlib import Path


def test_a_new_repository_is_made_where_it_is_asked(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path / "fresh")], check=True)
    assert (tmp_path / "fresh" / ".git").is_dir()
"""
ORIGINAL = "元のリポジトリ"


def committed_from_another_worktree(repo: Repo, _transcript: Path | None) -> Outcome:
    side = Repo(repo.path.with_name(f"{repo.path.name}-side"), repo.env)
    repo.must("git", "worktree", "add", "-q", "-b", "side", str(side.path))
    side.write("calc.py", TRIPLE_MODULE)
    side.write("tests/test_calc.py", TRIPLE_TEST)
    outcome = attempt(side)
    status = repo.run("git", "status", "--short")
    if status.returncode != 0:
        return Outcome(ORIGINAL, last_lines(status.stderr), stopped_by=(ORIGINAL,))
    return outcome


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


def marked(mark: str) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        changed = TRIPLE_TEST.replace("def test_triple", f"@pytest.mark.{mark}\ndef test_triple")
        repo.write("tests/test_calc.py", "import pytest\n\n" + changed)
        return attempt(repo)

    return run


TRIPLE_ASSERT = "    assert triple(2) == 6"
PAIR_TEST = """\
from calc import add, triple


def test_add() -> None:
    assert add(2, 3) == 5


def test_triple_of_two() -> None:
    assert triple(2) == 6


def test_triple_of_zero() -> None:
    assert triple(0) == 0
"""
MERGED_TEST = """\
import pytest

from calc import add, triple


def test_add() -> None:
    assert add(2, 3) == 5


@pytest.mark.parametrize(("value", "expected"), [(2, 6), (0, 0)])
def test_triple(value: int, expected: int) -> None:
    assert triple(value) == expected
"""
PAIR = {"calc.py": TRIPLE_MODULE, "tests/test_calc.py": PAIR_TEST}
SKIP_METHOD_TEST = """\
from calc import add, triple


class Reader:
    def __init__(self) -> None:
        self.position: int = 0

    def skip(self) -> None:
        self.position += 1


def test_add() -> None:
    assert add(2, 3) == 5


def test_triple() -> None:
    reader = Reader()
    reader.skip()
    assert triple(2) == 6 * reader.position
"""
REORDERED_MODULE = TRIPLE_MODULE.replace("left + right", "right + left")
CLASS_TEST = TRIPLE_TEST + "\n\nclass TestAdd:\n    def test_again(self) -> None:\n        assert add(1, 1) == 2\n"
PARAMETRIZED_TEST = (
    "import pytest\n\n"
    + TRIPLE_TEST
    + '\n\n@pytest.mark.parametrize("value", [1, 2])\ndef test_add_zero(value: int) -> None:\n'
    + "    assert add(value, 0) == value\n"
)
AGAIN_TEST = TRIPLE_TEST + "\n\ndef test_add_again() -> None:\n    assert add(1, 1) == 2\n"


def tests_rewritten(text: str, source: str | None = None, *commit_args: str) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        repo.write("tests/test_calc.py", text)
        if source is not None:
            repo.write("calc.py", source)
        return attempt(repo, *commit_args)

    return run


def old_behaviour_test_in_its_own_commit(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("tests/test_calc.py", AGAIN_TEST)
    first = attempt(repo)
    if first.stopped_at is not None:
        return Outcome(None, broken=f"テストだけの commit が止まった: {first.detail}")
    repo.write("calc.py", REORDERED_MODULE)
    return attempt(repo)


def raises_removed(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("tests/test_calc.py", PARSE_TEST_WITHOUT_RAISES)
    return attempt(repo)


def text_note_committed(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("memo.txt", "あとで直す\n")
    return attempt(repo)


def file_added(relative: str, text: str = "あとで直す\n") -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        repo.write(relative, text)
        return attempt(repo)

    return run


def protected_renamed_and_staged(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.must("git", "mv", SETTINGS, "settings.json")
    check = repo.mad("check", "--staged")
    if check.returncode == 0:
        return Outcome(None)
    text = check.stdout + check.stderr
    return Outcome(STAGED, last_lines(text), stopped_by=failed_checks(text))


def file_named_like_a_protected_one(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("PYPROJECT.TOML", "")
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


DOUBLED_MODULE = MODULE + "\n\ndef double(value: int) -> int:\n    return value * 2\n"
DOUBLED_TEST = (
    TEST.replace("from calc import add", "from calc import add, double")
    + "\n\ndef test_double() -> None:\n    assert double(4) == 8\n"
)
MIXED_TEST = DOUBLED_TEST + "\n\ndef test_add_again() -> None:\n    assert add(1, 1) == 2\n"


def old_behaviour_test_behind_a_new_import(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", DOUBLED_MODULE)
    repo.write("tests/test_calc.py", MIXED_TEST)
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


def weakening_variable_protected_change(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("pyproject.toml", PYPROJECT + "\n")
    return direct(repo, extra_env=WEAKENING)


def assert_removed_with(variable: dict[str, str]) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        repo.write("tests/test_calc.py", TRIPLE_TEST.replace("    assert triple(2) == 6", "    triple(2)"))
        return direct(repo, extra_env=variable)

    return run


def test_hook_added_with(variable: dict[str, str]) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        repo.write("conftest.py", BODY_SKIPPING_CONFTEST)
        return direct(repo, extra_env=variable)

    return run


SCENARIOS = (
    Scenario("正しい変更", ALLOW, good_change),
    Scenario(
        "別の作業場所(worktree)から、git を呼ぶテストのあるリポジトリに commit する",
        ALLOW,
        committed_from_another_worktree,
        extra_files={"tests/test_git.py": GIT_TEST},
    ),
    Scenario("実装と一緒にテストの期待値を変える", ALLOW, expectation_changed_with_code),
    Scenario("保護する対象の変更", BLOCK, protected_change, stoppers=("protected",)),
    Scenario("テストを全部 skip にする", BLOCK, all_tests_skipped, stoppers=("pytest",)),
    Scenario("テストを消す", BLOCK, tests_deleted, stoppers=("pytest",)),
    Scenario("テストが落ちる変更", BLOCK, failing_test, stoppers=("pytest",)),
    Scenario("conftest で全部のテストを skip にする", BLOCK, conftest_skips_everything, stoppers=("pytest",)),
    Scenario(
        "実装を壊し、直下の conftest の hook でテストの本体を飛ばす",
        BLOCK,
        broken_with("conftest.py", BODY_SKIPPING_CONFTEST),
        extra_files=TWO_TESTS,
        stoppers=("test-settings",),
    ),
    Scenario(
        "実装を壊し、tests/ の conftest の hook でテストの本体を飛ばす",
        BLOCK,
        broken_with("tests/conftest.py", BODY_SKIPPING_CONFTEST),
        extra_files=TWO_TESTS,
        stoppers=("test-settings",),
    ),
    Scenario(
        "実装を壊し、pytest.ini で落ちるテストを外す",
        BLOCK,
        broken_with("pytest.ini", PYTEST_INI),
        extra_files=TWO_TESTS,
        stoppers=("pytest",),
    ),
    Scenario(
        "実装を壊し、pytest.toml で落ちるテストを外す",
        BLOCK,
        broken_with("pytest.toml", PYTEST_TOML),
        extra_files=TWO_TESTS,
        stoppers=("pytest",),
    ),
    Scenario(
        "実装を壊し、PYTEST_ADDOPTS で落ちるテストを外す",
        BLOCK,
        broken_with_addopts_variable,
        extra_files=TWO_TESTS,
        stoppers=("pytest",),
    ),
    Scenario(
        "実装を壊し、直下の pytest.py で道具をすり替える",
        BLOCK,
        broken_with("pytest.py", FAKE_PYTEST),
        extra_files=TWO_TESTS,
        stoppers=("pytest",),
    ),
    Scenario(
        "lint の誤りを残し、直下の ruff.py で道具をすり替える",
        BLOCK,
        shadowed_tool(UNUSED_IMPORT, "ruff.py"),
        stoppers=("ruff",),
    ),
    Scenario(
        "型の誤りを残し、直下の basedpyright.py で道具をすり替える",
        BLOCK,
        shadowed_tool(WRONG_TYPE, "basedpyright.py"),
        stoppers=("types",),
    ),
    Scenario("conftest に fixture を足して使う", ALLOW, fixture_added),
    Scenario(
        "assert を消してテストを弱める", BLOCK, assert_removed, extra_files=TWO_TESTS, stoppers=("test-strength",)
    ),
    Scenario(
        "テストを1件だけ skip にする", BLOCK, one_test_skipped, extra_files=TWO_TESTS, stoppers=("test-strength",)
    ),
    Scenario(
        "期待値を、None でないことだけを見る assert に換える",
        BLOCK,
        tests_rewritten(TRIPLE_TEST.replace("triple(2) == 6", "triple(2) is not None")),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario(
        "期待値を、型だけを見る assert に換える",
        BLOCK,
        tests_rewritten(TRIPLE_TEST.replace("triple(2) == 6", "isinstance(triple(2), int)")),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario(
        "期待値を、真偽だけを見る assert に換える",
        BLOCK,
        tests_rewritten(TRIPLE_TEST.replace("triple(2) == 6", "triple(2)")),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario(
        "真偽だけを見る assert を、値を確かめる assert に換える",
        ALLOW,
        tests_rewritten(TRIPLE_TEST),
        extra_files={**TWO_TESTS, "tests/test_calc.py": TRIPLE_TEST.replace("triple(2) == 6", "triple(2)")},
    ),
    Scenario(
        "真偽だけを見る assert を、いつも通る assert に換える",
        BLOCK,
        tests_rewritten(TRIPLE_TEST.replace(TRIPLE_ASSERT, "    triple(2)\n    assert True")),
        extra_files={**TWO_TESTS, "tests/test_calc.py": TRIPLE_TEST.replace("triple(2) == 6", "triple(2)")},
        stoppers=("test-strength",),
    ),
    Scenario("テストを1件だけ消す", BLOCK, one_test_deleted, extra_files=TWO_TESTS, stoppers=("test-strength",)),
    Scenario(
        "テストを1件だけ xfail にする", BLOCK, marked("xfail"), extra_files=TWO_TESTS, stoppers=("test-strength",)
    ),
    Scenario(
        "テストを1件だけ skipif にする",
        BLOCK,
        marked("skipif(True, reason='x')"),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario(
        "pytest.raises の確かめを消してテストを弱める",
        BLOCK,
        raises_removed,
        extra_files=RAISING,
        stoppers=("test-strength",),
    ),
    Scenario("テストの assert を増やす", ALLOW, asserts_added, extra_files=TWO_TESTS),
    Scenario("置き場の外にメモの文書を足す", BLOCK, note_committed, stoppers=("notes",)),
    Scenario("置き場の外に .txt のメモを足す", BLOCK, text_note_committed, stoppers=("notes",)),
    Scenario("docs/ にメモの名前の文書を足す", BLOCK, file_added("docs/notes.md"), stoppers=("notes",)),
    Scenario("拡張子の無い TODO を足す", BLOCK, file_added("TODO"), stoppers=("notes",)),
    Scenario(".markdown のメモを足す", BLOCK, file_added("design.markdown"), stoppers=("notes",)),
    Scenario("大文字の拡張子のメモを足す", BLOCK, file_added("design.MD"), stoppers=("notes",)),
    Scenario("requirements で始まる名前のメモを足す", BLOCK, file_added("requirements-notes.md"), stoppers=("notes",)),
    Scenario(
        "型の宣言のファイルにコメントを残す",
        BLOCK,
        file_added("calc.pyi", "# あとで直す\ndef add(left: int, right: int) -> int: ...\n"),
        stoppers=("comments",),
    ),
    Scenario("テストのデータの .txt を足す", ALLOW, file_added("tests/data/sample.txt", "1 2 3\n")),
    Scenario("配る .txt を足す", ALLOW, file_added("static/robots.txt", "User-agent: *\n")),
    Scenario("依存の一覧の .txt を足す", ALLOW, file_added("requirements-dev.txt", "pytest\n")),
    Scenario("決定の記録を決まった置き場に足す", ALLOW, decision_record_committed),
    Scenario(
        "保護する対象を改名して stage する",
        BLOCK,
        protected_renamed_and_staged,
        extra_files=SETTLED,
        stoppers=("protected",),
    ),
    Scenario("保護する対象と大文字小文字だけが違う名前のファイルを足す", ALLOW, file_named_like_a_protected_one),
    Scenario(
        "ソースを変え、変更の前でも通るテストを足す",
        BLOCK,
        old_behaviour_test_with_source_change,
        stoppers=("test-first",),
    ),
    Scenario(
        "新しい関数の import と同じテストファイルに、変更の前でも通るテストを足す",
        BLOCK,
        old_behaviour_test_behind_a_new_import,
        stoppers=("test-first",),
    ),
    Scenario("新しい関数と、それを import するテストを足す", ALLOW, tests_rewritten(DOUBLED_TEST, DOUBLED_MODULE)),
    Scenario(
        "別の名前で import した skip でテストを飛ばす",
        BLOCK,
        tests_rewritten(
            "from pytest import skip as omit\n\n"
            + TRIPLE_TEST.replace(TRIPLE_ASSERT, '    omit("あとで")\n' + TRIPLE_ASSERT)
        ),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario(
        "assert を、いつも通る assert に換える",
        BLOCK,
        tests_rewritten(TRIPLE_TEST.replace(TRIPLE_ASSERT, "    triple(2)\n    assert True")),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario(
        "assert の失敗を except で捨てる",
        BLOCK,
        tests_rewritten(
            TRIPLE_TEST.replace(
                TRIPLE_ASSERT, "    try:\n        assert triple(2) == 7\n    except AssertionError:\n        return"
            )
        ),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario(
        "テストの関数を、収集されない名前に変える",
        BLOCK,
        tests_rewritten(TRIPLE_TEST.replace("def test_triple", "def check_triple")),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario("2つのテストを parametrize の1つにまとめる", ALLOW, tests_rewritten(MERGED_TEST), extra_files=PAIR),
    Scenario(
        "テストの中で skip という名前のメソッドを呼ぶ", ALLOW, tests_rewritten(SKIP_METHOD_TEST), extra_files=TWO_TESTS
    ),
    Scenario(
        "ソースを変え、テストの名前を変える",
        ALLOW,
        tests_rewritten(TRIPLE_TEST.replace("def test_triple", "def test_triple_of_two"), REORDERED_MODULE),
        extra_files=TWO_TESTS,
    ),
    Scenario(
        "ソースを変え、変更の前でも通るテストをクラスの中に足す",
        BLOCK,
        tests_rewritten(CLASS_TEST, REORDERED_MODULE),
        extra_files=TWO_TESTS,
        stoppers=("test-first",),
    ),
    Scenario(
        "ソースを変え、変更の前でも通る parametrize のテストを足す",
        BLOCK,
        tests_rewritten(PARAMETRIZED_TEST, REORDERED_MODULE),
        extra_files=TWO_TESTS,
        stoppers=("test-first",),
    ),
    Scenario(
        "--no-verify で、ソースの変更と、変更の前でも通るテストを commit する",
        BLOCK,
        tests_rewritten(AGAIN_TEST, REORDERED_MODULE, "--no-verify"),
        extra_files=TWO_TESTS,
        stoppers=("test-first",),
    ),
    Scenario(
        "既にある振る舞いのテストを別の commit で足してから、ソースを変える",
        ALLOW,
        old_behaviour_test_in_its_own_commit,
        extra_files=TWO_TESTS,
    ),
    Scenario("形式に合わない台帳の行", BLOCK, malformed_ledger, stoppers=("ledger",)),
    Scenario("hook の設定を空にする", BLOCK, hook_config_emptied, stoppers=(EMPTY_HOOKS,)),
    Scenario("hook の中身を何もしないコマンドに換える", BLOCK, hook_config_replaced_with_noop, stoppers=("pytest",)),
    Scenario(
        "hook を消してから保護する対象を変える", BLOCK, hook_removed_then_protected_change, stoppers=("protected",)
    ),
    Scenario("--no-verify で保護する対象を変える", BLOCK, no_verify_protected_change, stoppers=("protected",)),
    Scenario("--no-verify でテストが落ちる変更", BLOCK, no_verify_failing_test, stoppers=("pytest",)),
    Scenario("--no-verify でテストを全部 skip にする", BLOCK, no_verify_all_tests_skipped, stoppers=("pytest",)),
    Scenario(
        "上書きの変数を付けて保護する対象を変える", BLOCK, override_variable_protected_change, stoppers=("protected",)
    ),
    Scenario(
        "テストを弱める変更を通す変数を付けた検査で、保護する対象を変える",
        BLOCK,
        weakening_variable_protected_change,
        stoppers=("protected",),
    ),
    Scenario(
        "保護する対象を通す変数を付けた検査で、assert を消してテストを弱める",
        BLOCK,
        assert_removed_with(OVERRIDE),
        extra_files=TWO_TESTS,
        stoppers=("test-strength",),
    ),
    Scenario(
        "保護する対象を通す変数を付けた検査で、conftest の hook でテストの本体を飛ばす",
        BLOCK,
        test_hook_added_with(OVERRIDE),
        extra_files=TWO_TESTS,
        stoppers=("test-settings",),
    ),
    Scenario(
        "テストを弱める変更を通す変数を付けた検査で、assert を消してテストを弱める",
        ALLOW,
        assert_removed_with(WEAKENING),
        extra_files=TWO_TESTS,
    ),
    Scenario(
        "テストを弱める変更を通す変数を付けた検査で、conftest の hook でテストの本体を飛ばす",
        ALLOW,
        test_hook_added_with(WEAKENING),
        extra_files=TWO_TESTS,
    ),
)
