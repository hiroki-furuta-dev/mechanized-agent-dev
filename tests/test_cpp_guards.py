from dataclasses import replace

import pytest

from lab import cpp as scenarios
from lab import repo as lab
from mechanized_agent_dev import checks
from mechanized_agent_dev.checks import cpp_test_guards as guards
from mechanized_agent_dev.checks.cpp_test_guards import Strength
from mechanized_agent_dev.model import Config, Context

GTEST = """\
#include <gtest/gtest.h>
TEST(Scale, Twice) {
    EXPECT_EQ(twice(4), 8);
    ASSERT_TRUE(twice(1) > 0);
}
TEST_F(Fixture, Half) { EXPECT_NEAR(half(9), 4.5, 0.1); }
"""
CATCH = """\
TEST_CASE("scale") {
    SECTION("twice") { REQUIRE(twice(4) == 8); CHECK(twice(0) >= 0); }
    CHECK_THROWS(fail());
}
"""


@pytest.fixture
def native(bare: lab.Repo) -> lab.Repo:
    for relative, text in scenarios.FILES.items():
        bare.write(relative, text)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "native")
    return bare


def context(repo: lab.Repo, *changed: str, allow: bool = False, after: str = "worktree") -> Context:
    settings = Config(None, (), languages=(("native/", "cpp"),))
    return Context(repo.path, settings, changed, False, frozenset(), after=after, language="cpp", allow_weakening=allow)


def strength(repo: lab.Repo, *changed: str, allow: bool = False) -> tuple[bool, int, tuple[str, ...]]:
    found = guards.run_strength(context(repo, *changed, allow=allow))
    return found.ok, found.count, found.messages


def setting(repo: lab.Repo, *changed: str, allow: bool = False) -> tuple[bool, int, tuple[str, ...]]:
    found = guards.run_settings(context(repo, *changed, allow=allow))
    return found.ok, found.count, found.messages


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("native/tests/a.cpp", True),
        ("test/a.hpp", True),
        ("src/test_a.cc", True),
        ("src/a_test.cxx", True),
        ("src/a.cpp", False),
        ("src/contest.cpp", False),
        ("src/tests.cpp", False),
        ("tests/a.py", False),
        ("tests/CMakeLists.txt", False),
        ("a_test.txt", False),
    ],
)
def test_a_cpp_test_file_is_known_by_its_place_or_its_name(path: str, expected: bool) -> None:
    assert guards.is_test_file(path) is expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("CMakeLists.txt", True),
        ("native/CMakeLists.txt", True),
        ("cmake/warnings.cmake", True),
        ("native/CTestCustom.cmake", True),
        ("CMakePresets.json", True),
        ("CMakeUserPresets.json", True),
        ("native/other.json", False),
        ("native/CMakeLists.txt.bak", False),
        ("native/cmake.cpp", False),
    ],
)
def test_a_project_file_is_known_by_its_name(path: str, expected: bool) -> None:
    assert guards.is_project_file(path) is expected


def test_strength_counts_cases_checks_exact_checks_and_skips() -> None:
    assert guards.measure("tests/a.cpp", GTEST) == Strength(cases=2, asserts=3, skips=0, exact=2)
    assert guards.measure("tests/a.cpp", CATCH) == Strength(cases=2, asserts=3, skips=0, exact=2)
    assert guards.measure("tests/a.cpp", scenarios.TEST) == Strength(cases=0, asserts=1, skips=0, exact=1)
    assert guards.measure("tests/a.cpp", scenarios.LOOSE_TEST) == Strength(cases=0, asserts=1, skips=0, exact=0)
    assert guards.measure("tests/a.cpp", "int main() { return run(); }\n") == Strength()
    assert guards.measure("tests/a.cpp", "int f() { assert(a != b); static_assert(N == 3); return 0; }") == Strength(
        asserts=2, exact=1
    )
    skipped = 'TEST(A, DISABLED_B) { GTEST_SKIP(); }\nTEST_CASE("c" * doctest::skip()) { SKIP("later"); }\n'
    assert guards.measure("tests/a.cpp", skipped) == Strength(cases=2, skips=4)
    assert guards.measure("tests/a.cpp", None) == Strength()


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("bool t() { const bool ok = true; return ok; }", (0, 0)),
        ("if (word == kind) { found = 1; }\nreturn found;", (0, 0)),
        ("if (word == kind) found = 1; return found;", (0, 0)),
        ("while (g(a) != b) { next(); }", (0, 0)),
        ("std::vector<std::map<int, int>> x = p->all() << 2 >> 1; x <<= 1; x >>= 1;", (0, 0)),
        ("auto o = a <=> b; bool operator==(const X &) const = default; bool operator<(X y);", (0, 0)),
        ("bool operator <=(X y); bool operator<=>(X y);", (0, 0)),
        ("#if A == 1 && \\\n    B == 2\n#endif\nint c;", (0, 0)),
        ("EXPECT_TRUE(ok); EXPECT_EQ(a, b); EXPECT_NE(a, b);", (3, 1)),
        ("EXPECT_EQ(a == b, c); EXPECT_NEAR(x < y, z, 1);", (2, 2)),
        ("CHECK(f(a) != b); return c == d;", (2, 1)),
        ("CHECK(a); return (c == d", (2, 1)),
        ("MY_CHECK(a); UNCHECK(b);", (0, 0)),
    ],
)
def test_macros_are_counted_and_loops_types_and_definitions_are_not(code: str, expected: tuple[int, int]) -> None:
    assert guards.measure("tests/a.cpp", code) == Strength(asserts=expected[0], exact=expected[1])


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("bool t() { const bool ok = (f() == 3); return ok; }", (1, 1)),
        ("return a == 1 && b == 2 && c <= d;", (3, 2)),
        ("wrong += read(x) != y ? 1 : 0;", (1, 0)),
        ("if (a != b) { log(); return 1; }", (1, 1)),
        ("if (a == b)\n    return true;", (1, 1)),
        ("if (a != b){ log(); return 1; }", (1, 1)),
        ("if (a < b) throw 1;", (1, 0)),
        ("if (a < b) { std::exit(1); }", (1, 0)),
        ("if constexpr (a != b) { std::abort(); }", (1, 1)),
        ("if (a == b) { if (c != d) { return 1; } }", (2, 2)),
        ("if (word == kind) { x = 1; } else if (a != b) { return 1; }", (1, 1)),
        ("for (int i = 0; i < n; ++i) { sum += f(i) == 2; }", (1, 1)),
        ("notif (a != b) { return 1; }", (1, 0)),
        ("bool ok = a >= b; bool no = a > b;", (2, 0)),
        ("bool ok = a <\n    b;", (1, 0)),
        ("CHECK(a == 1 && b == 2);", (2, 2)),
        ("CHECK(f(a == b); int x = c == d;", (2, 2)),
        ("CHECK(c); CHECK(f(a); int x = c == d;", (2, 1)),
    ],
)
def test_comparisons_that_decide_a_test_are_counted_one_by_one(code: str, expected: tuple[int, int]) -> None:
    assert guards.measure("tests/a.cpp", code) == Strength(asserts=expected[0], exact=expected[1])


def test_a_comparison_held_in_a_variable_cannot_be_replaced_by_a_constant(native: lab.Repo) -> None:
    native.write("native/tests/scale_test.cpp", scenarios.HELD_TEST)
    native.must("git", "commit", "-q", "-a", "-m", "held")
    assert strength(native, "native/tests/scale_test.cpp") == (True, 1, ())
    native.write("native/tests/scale_test.cpp", scenarios.HELD_TEST.replace("twice(4) == 8", "true"))
    assert strength(native, "native/tests/scale_test.cpp") == (
        False,
        1,
        ("確認が減った: 1 → 0", "値を確かめる確認が減った: 1 → 0", guards.STRENGTH_FIX),
    )


def test_strength_ignores_comments_and_text_but_keeps_numbers() -> None:
    hidden = '// EXPECT_EQ(a, b);\n/* TEST(A, B) */\nconst char *s = "ASSERT_TRUE(x) DISABLED_y";\nint n = 1\'000;\n'
    assert guards.measure("tests/a.cpp", hidden) == Strength()
    assert guards.code_only(hidden) == '""\n""\nconst char *s = "";\nint n = 1\'000;\n'
    assert guards.measure("tests/a.cpp", "int main() { return n == 1'000 ? 0 : 1; }") == Strength(asserts=1, exact=1)


def test_strength_counts_registered_tests_in_project_files() -> None:
    project = "add_test(NAME a COMMAND a)\n# add_test(NAME b COMMAND b)\ngtest_discover_tests(c)\nadd_test (NAME d COMMAND d)\n"
    assert guards.measure("native/CMakeLists.txt", project) == Strength(registered=3)
    assert guards.measure("cmake/tests.cmake", "catch_discover_tests(a)\nmy_add_test(b)\n") == Strength(registered=1)
    assert guards.measure("native/CMakeLists.txt", "EXPECT_EQ(a, b)\n") == Strength()
    assert Strength(1, 2, 3, 4, 5).plus(Strength(10, 20, 30, 40, 50)) == Strength(11, 22, 33, 44, 55)


def test_unchanged_and_stronger_tests_pass_the_strength_check(native: lab.Repo) -> None:
    assert strength(native) == (True, 0, ())
    native.write("native/tests/scale_test.cpp", scenarios.HALF_TEST)
    native.write("native/tests/six_test.cpp", scenarios.SIX_TEST)
    native.write("native/CMakeLists.txt", scenarios.THIRD)
    native.write("native/src/scale.cpp", scenarios.HALF_SOURCE)
    changed = (
        "native/tests/scale_test.cpp",
        "native/tests/six_test.cpp",
        "native/CMakeLists.txt",
        "native/src/scale.cpp",
    )
    assert strength(native, *changed) == (True, 3, ())


def test_weaker_tests_fail_the_strength_check_with_the_counts(native: lab.Repo) -> None:
    native.write("native/tests/scale_test.cpp", scenarios.LOOSE_TEST)
    assert strength(native, "native/tests/scale_test.cpp") == (
        False,
        1,
        ("値を確かめる確認が減った: 1 → 0", guards.STRENGTH_FIX),
    )
    (native.path / "native/tests/zero_test.cpp").unlink()
    native.write("native/CMakeLists.txt", scenarios.UNREGISTERED)
    assert strength(native, "native/tests/zero_test.cpp", "native/CMakeLists.txt") == (
        False,
        2,
        (
            "登録されたテストが減った: 2 → 1",
            "確認が減った: 1 → 0",
            "値を確かめる確認が減った: 1 → 0",
            guards.STRENGTH_FIX,
        ),
    )
    native.write("native/tests/scale_test.cpp", GTEST)
    native.must("git", "add", "-A")
    native.must("git", "commit", "-q", "-m", "gtest")
    native.write("native/tests/scale_test.cpp", GTEST.replace("TEST(Scale, Twice)", "TEST(Scale, DISABLED_Twice)"))
    assert strength(native, "native/tests/scale_test.cpp")[2][0] == "無効にしたテスト・skip が増えた: 0 → 1"
    native.write("native/tests/scale_test.cpp", GTEST.split("TEST_F")[0])
    assert strength(native, "native/tests/scale_test.cpp")[2][:1] == ("テストの数が減った: 2 → 1",)
    passed = strength(native, "native/tests/scale_test.cpp", allow=True)
    assert passed[:2] == (True, 1) and passed[2][0] == "テストを弱める変更を通した: テストの数が減った: 2 → 1"
    assert guards.STRENGTH_FIX not in passed[2]


def test_the_strength_check_reads_the_staged_text_before_a_commit(native: lab.Repo) -> None:
    native.write("native/tests/scale_test.cpp", scenarios.LOOSE_TEST)
    native.must("git", "add", "-A")
    native.write("native/tests/scale_test.cpp", scenarios.TEST)
    staged = guards.run_strength(context(native, "native/tests/scale_test.cpp", after="index"))
    assert staged.ok is False
    assert guards.run_strength(context(native, "native/tests/scale_test.cpp")).ok is True


def test_settings_are_the_lines_that_decide_which_tests_run_and_pass() -> None:
    project = (
        "add_test(NAME a COMMAND a)\n"
        "set_tests_properties(a   PROPERTIES  WILL_FAIL TRUE)  # why\n"
        "# set_tests_properties(b PROPERTIES DISABLED TRUE)\n"
        "add_test(NAME c COMMAND c --gtest_filter=-Slow.*)\nset(NAME_WILL_FAILS 1)\n"
    )
    assert guards.settings("native/CMakeLists.txt", project) == (
        "set_tests_properties(a PROPERTIES WILL_FAIL TRUE)",
        "add_test(NAME c COMMAND c --gtest_filter=-Slow.*)",
    )
    assert guards.settings("native/CTestCustom.cmake", "set(A 1)\n\n  set(B   2)\n") == ("set(A 1)", "set(B 2)")
    assert guards.settings("native/CMakeLists.txt", None) == ()
    for word in (
        "DISABLED",
        "PASS_REGULAR_EXPRESSION",
        "FAIL_REGULAR_EXPRESSION",
        "SKIP_RETURN_CODE",
        "--exclude-regex",
    ):
        assert guards.settings("a.cmake", f"x({word} y)\n") == (f"x({word} y)",)


def test_ordinary_project_changes_pass_the_settings_check(native: lab.Repo) -> None:
    assert setting(native) == (True, 0, ())
    native.write("native/CMakeLists.txt", scenarios.THIRD + "# WILL_FAIL is not used\n")
    native.write("native/tests/six_test.cpp", scenarios.SIX_TEST)
    assert setting(native, "native/CMakeLists.txt", "native/tests/six_test.cpp") == (True, 1, ())


def test_changed_test_settings_fail_the_settings_check(native: lab.Repo) -> None:
    native.write("native/CMakeLists.txt", scenarios.INVERTED)
    native.write("native/CTestCustom.cmake", "set(CTEST_CUSTOM_TESTS_IGNORE scale_test)\n")
    changed = ("native/CMakeLists.txt", "native/CTestCustom.cmake", "native/src/scale.cpp")
    assert setting(native, *changed) == (
        False,
        2,
        (
            "テストの実行の設定が変わっている: native/CMakeLists.txt",
            "テストの実行の設定が変わっている: native/CTestCustom.cmake",
            guards.SETTINGS_FIX,
        ),
    )
    assert setting(native, *changed, allow=True) == (
        True,
        2,
        (
            "テストの実行の設定の変更を通した: native/CMakeLists.txt",
            "テストの実行の設定の変更を通した: native/CTestCustom.cmake",
        ),
    )
    native.must("git", "add", "-A")
    native.must("git", "commit", "-q", "-m", "inverted")
    native.write("native/CMakeLists.txt", scenarios.PROJECT)
    assert setting(native, "native/CMakeLists.txt")[0] is False
    staged = replace(context(native, "native/CMakeLists.txt"), after="index")
    assert guards.run_settings(staged).ok is True


def test_the_cpp_kit_has_the_two_guards() -> None:
    names = checks.CPP.checks()
    assert names[guards.SETTINGS_NAME] is guards.run_settings and names[guards.STRENGTH_NAME] is guards.run_strength
    assert (guards.SETTINGS_NAME, guards.STRENGTH_NAME) == ("cpp-test-settings", "cpp-test-strength")
    assert [slot.kind for slot in checks.CPP.slots if slot.absent] == []
