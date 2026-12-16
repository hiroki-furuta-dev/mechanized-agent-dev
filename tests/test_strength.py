import ast
from pathlib import Path

import pytest

from lab import manual
from lab import repo as lab
from mechanized_agent_dev.checks import python_test_strength
from mechanized_agent_dev.checks.python_test_strength import Strength
from mechanized_agent_dev.model import Config, Context, Result

NAME = "test-strength"
TEST_PATH = "tests/test_calc.py"
EXPECTED = "add(2, 3) == 5"
WEAK = lab.TEST.replace(f"    assert {EXPECTED}", "    add(2, 3)")
BROAD = lab.TEST.replace(EXPECTED, "add(2, 3)")
SKIPPED = "import pytest\n\n" + lab.TEST.replace("def test_add", "@pytest.mark.skip\ndef test_add")
EVERY_COUNT = """\
import pytest
import unittest as ut
from pytest import skip as leave


def helper() -> None:
    assert True


def test_plain() -> None:
    assert value() == 1
    assert True
    assert value()


async def test_waiting() -> None:
    with pytest.raises(ValueError), pytest.warns(UserWarning):
        value()


@pytest.mark.skip
def test_marked() -> None:
    leave("later")


@ut.skip("later")
def later() -> None:
    try:
        assert value() == 2
        with pytest.raises(KeyError):
            value()
    except AssertionError:
        pass
"""
WEIGHTED = """\
import pytest


@pytest.mark.parametrize("value", [1, 2, 3])
def test_many(value: int) -> None:
    assert value
    assert value + 0 == value
    with pytest.raises(ValueError):
        int("x")


def test_gone() -> None:
    assert 1 + 1
"""
MANY = """\
import pytest

from calc import add


@pytest.mark.parametrize("value", [1, 2, 3])
def test_add(value: int) -> None:
    assert add(value, 0) == value
"""


def context(
    repo: lab.Repo,
    *changed: str,
    allow: bool = False,
    protected: bool = False,
    before: str = "HEAD",
    after: str = "worktree",
) -> Context:
    config = Config(language="python", protected=())
    return Context(repo.path, config, changed, protected, frozenset(), before, after, allow_weakening=allow)


def counts(source: str | None, instances: dict[str, int] | None = None) -> tuple[int, int, int]:
    found = python_test_strength.measure(source, instances)
    return found.tests, found.asserts, found.skips


def started(tmp_path: Path, files: dict[str, str]) -> lab.Repo:
    return lab.create(tmp_path / "repo", hook_tool=None, extra_files=files)


def test_tests_asserts_and_skips_are_counted() -> None:
    assert counts(EVERY_COUNT) == (3, 4, 3)


def test_nothing_is_counted_without_a_readable_source() -> None:
    assert counts(None) == (0, 0, 0)
    assert counts("def test_broken(:\n    assert value() == 1\n") == (0, 0, 0)


def test_asserts_are_weighted_by_the_collected_instances() -> None:
    assert counts(WEIGHTED) == (2, 4, 0)
    assert counts(WEIGHTED, {"test_many": 3}) == (2, 9, 0)


def test_the_sum_adds_each_count() -> None:
    total = Strength(1, 2, 3).plus(Strength(10, 20, 30))
    assert (total.tests, total.asserts, total.skips) == (11, 22, 33)


def test_a_change_outside_the_tests_is_not_measured(bare: lab.Repo) -> None:
    bare.write("calc.py", manual.TRIPLE_MODULE)
    (bare.path / TEST_PATH).unlink()
    assert python_test_strength.run(context(bare, "calc.py")) == Result(NAME, True, 0)


@pytest.mark.parametrize(
    ("before", "after"), [(lab.TEST, lab.TEST.replace(EXPECTED, "add(3, 4) == 7")), (BROAD, lab.TEST)]
)
def test_a_rewritten_test_that_is_not_weaker_passes(tmp_path: Path, before: str, after: str) -> None:
    repo = started(tmp_path, {TEST_PATH: before})
    repo.write(TEST_PATH, after)
    assert python_test_strength.run(context(repo, TEST_PATH)) == Result(NAME, True, 1)


def test_a_removed_assert_is_named_with_the_way_to_fix_it(bare: lab.Repo) -> None:
    bare.write(TEST_PATH, WEAK)
    found = python_test_strength.run(context(bare, TEST_PATH))
    assert (found.name, found.ok, found.count) == (NAME, False, 1)
    assert (found.messages[0], found.messages[-1]) == ("assert が減った: 1 → 0", python_test_strength.FIX)


def test_a_deleted_test_is_named(tmp_path: Path) -> None:
    repo = started(tmp_path, manual.TWO_TESTS)
    repo.write(TEST_PATH, lab.TEST)
    found = python_test_strength.run(context(repo, TEST_PATH))
    assert found.messages[:2] == ("収集されるテストが減った: 2 → 1", "assert が減った: 2 → 1")


def test_a_removed_instance_of_a_parametrized_test_is_named(tmp_path: Path) -> None:
    repo = started(tmp_path, {TEST_PATH: MANY})
    repo.write(TEST_PATH, MANY.replace("[1, 2, 3]", "[1, 2]"))
    found = python_test_strength.run(context(repo, TEST_PATH))
    assert found.messages[:2] == ("収集されるテストが減った: 3 → 2", "assert が減った: 3 → 2")


def test_the_tests_in_the_file_are_counted_when_they_cannot_be_collected(bare: lab.Repo) -> None:
    bare.write(TEST_PATH, "import no_such_module\n")
    found = python_test_strength.run(context(bare, TEST_PATH))
    assert found.messages[:2] == ("収集されるテストが減った: 1 → 0", "assert が減った: 1 → 0")


def test_an_added_skip_is_named(bare: lab.Repo) -> None:
    bare.write(TEST_PATH, SKIPPED)
    found = python_test_strength.run(context(bare, TEST_PATH))
    assert (found.ok, found.messages[0]) == (False, "skip・xfail が増えた: 0 → 1")


def test_a_weaker_test_passes_with_a_note_when_allowed(bare: lab.Repo) -> None:
    bare.write(TEST_PATH, WEAK)
    found = python_test_strength.run(context(bare, TEST_PATH, allow=True))
    assert (found.ok, found.count) == (True, 1)
    assert found.messages[0] == "テストを弱める変更を通した: assert が減った: 1 → 0"
    assert python_test_strength.FIX not in found.messages


def test_a_weaker_test_is_stopped_when_only_protected_changes_are_allowed(bare: lab.Repo) -> None:
    bare.write(TEST_PATH, WEAK)
    found = python_test_strength.run(context(bare, TEST_PATH, protected=True))
    assert (found.ok, found.messages[0]) == (False, "assert が減った: 1 → 0")


def test_the_staged_or_committed_test_file_is_measured(bare: lab.Repo) -> None:
    bare.write(TEST_PATH, WEAK)
    bare.stage(TEST_PATH)
    bare.write(TEST_PATH, lab.TEST)
    assert python_test_strength.run(context(bare, TEST_PATH)).ok is True
    assert python_test_strength.run(context(bare, TEST_PATH, after="index")).messages[0] == "assert が減った: 1 → 0"
    bare.commit("weaker")
    found = python_test_strength.run(context(bare, TEST_PATH, before="HEAD~1", after="head"))
    assert found.messages[0] == "assert が減った: 1 → 0"


@pytest.mark.parametrize(
    ("test", "expected"),
    [
        ("value() == 1", True),
        ("1 < value() <= 3", True),
        ("value() is None", True),
        ("name in names()", True),
        ("value() != 1 == flag", True),
        ("value() != 1", False),
        ("value() is not None", False),
        ("value() != 1 is not None", False),
        ("value()", False),
        ("isinstance(value(), int)", False),
        ("not value() == 1", False),
        ("value() == 1 and value()", True),
        ("value() and value() is not None", False),
        ("value() == 1 or value() == 2", True),
        ("value() == 1 or value()", False),
    ],
)
def test_only_a_comparison_with_a_value_checks_a_value(test: str, expected: bool) -> None:
    assert python_test_strength.checks_a_value(ast.parse(test, mode="eval").body) is expected


def test_asserts_that_check_a_value_are_counted_apart() -> None:
    assert python_test_strength.measure(EVERY_COUNT).exact == 3
    assert python_test_strength.measure(WEIGHTED).exact == 2
    assert python_test_strength.measure(WEIGHTED, {"test_many": 3}).exact == 6
    assert Strength(1, 2, 3, 4).plus(Strength(10, 20, 30, 40)).exact == 44


@pytest.mark.parametrize("broad", ["add(2, 3) is not None", "isinstance(add(2, 3), int)", "add(2, 3)"])
def test_an_expected_value_replaced_by_a_broad_assert_is_named(bare: lab.Repo, broad: str) -> None:
    bare.write(TEST_PATH, lab.TEST.replace(EXPECTED, broad))
    found = python_test_strength.run(context(bare, TEST_PATH))
    assert found == Result(NAME, False, 1, ("値を確かめる assert が減った: 1 → 0", python_test_strength.FIX))


def test_a_removed_assert_that_checked_a_value_names_both_counts(bare: lab.Repo) -> None:
    bare.write(TEST_PATH, WEAK)
    found = python_test_strength.run(context(bare, TEST_PATH))
    assert found.messages[:2] == ("assert が減った: 1 → 0", "値を確かめる assert が減った: 1 → 0")
