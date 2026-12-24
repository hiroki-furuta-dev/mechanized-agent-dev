from dataclasses import replace

import pytest

from lab import csharp as scenarios
from lab import repo as lab
from mechanized_agent_dev import checks
from mechanized_agent_dev.checks import csharp_test_guards as guards
from mechanized_agent_dev.checks.csharp_test_guards import Strength
from mechanized_agent_dev.model import Config, Context

TEST_FILE = "core/Scale.Tests/ScalerTests.cs"
TEST_PROJECT = "core/Scale.Tests/Scale.Tests.csproj"
SOLUTION = "core/Demo.sln"
XUNIT = """\
public class ScalerTests
{
    [Fact]
    public void Twice() => Assert.Equal(8, Scaler.Twice(4));

    [Theory]
    [InlineData(1)]
    [InlineData(2), Xunit.InlineDataAttribute(3)]
    public void Positive(int value) { Assert.True(Scaler.Twice(value) > 0); Assert.NotNull(value.ToString()); }
}
"""
NUNIT = """\
[TestFixture]
public class Tests
{
    [Test, Ignore("later")]
    public void One() { Assert.That(Scaler.Twice(4), Is.EqualTo(8)); Assert.AreEqual(1, 1); }

    [TestCase(1)]
    [NUnit.Framework.Explicit]
    public void Two(int value) { value.Should().Be(1); value.ShouldBe(1); Assert.Ignore("no"); }
}
"""


@pytest.fixture
def sharp(bare: lab.Repo) -> lab.Repo:
    for relative, text in scenarios.FILES.items():
        bare.write(relative, text)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "sharp")
    return bare


def context(repo: lab.Repo, *changed: str, allow: bool = False, after: str = "worktree") -> Context:
    settings = Config(None, (), languages=(("core/", "csharp"),))
    return Context(
        repo.path, settings, changed, False, frozenset(), after=after, language="csharp", allow_weakening=allow
    )


def strength(repo: lab.Repo, *changed: str, allow: bool = False) -> tuple[bool, int, tuple[str, ...]]:
    found = guards.run_strength(context(repo, *changed, allow=allow))
    return found.ok, found.count, found.messages


def setting(repo: lab.Repo, *changed: str, allow: bool = False) -> tuple[bool, int, tuple[str, ...]]:
    found = guards.run_settings(context(repo, *changed, allow=allow))
    return found.ok, found.count, found.messages


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("core/Scale.Tests/ScalerTests.cs", True),
        ("core/Scale.Tests/Helper.cs", True),
        ("core/UnitTest/Helper.cs", True),
        ("tests/Helper.cs", True),
        ("Test/Helper.cs", True),
        ("core/Scale/ScalerTest.cs", True),
        ("core/Scale/Scaler.cs", False),
        ("core/Contest/Entry.cs", False),
        ("core/Scale/Latest.cs", False),
        ("core/Scale.Tests/readme.md", False),
        ("core/Scale.Tests/Scale.Tests.csproj", False),
    ],
)
def test_test_files_are_found_by_their_place_and_name(path: str, expected: bool) -> None:
    assert guards.is_test_file(path) is expected


@pytest.mark.parametrize(
    ("path", "project", "whole"),
    [
        ("core/Scale/Scale.csproj", True, False),
        ("core/Demo.sln", True, False),
        ("Directory.Build.props", True, False),
        ("Directory.Build.targets", True, False),
        ("core/test.runsettings", True, True),
        ("core/old.testsettings", True, True),
        ("core/Scale.Tests/xunit.runner.json", True, True),
        ("core/Scale.Tests/testconfig.json", True, True),
        ("core/Scale.Tests/appsettings.json", False, False),
        ("core/Scale/Scaler.cs", False, False),
    ],
)
def test_project_files_and_setting_files_are_told_apart(path: str, project: bool, whole: bool) -> None:
    assert (guards.is_project_file(path), guards.is_setting_file(path)) == (project, whole)


def test_strength_counts_cases_asserts_skips_and_exact_checks() -> None:
    assert guards.measure(TEST_FILE, XUNIT) == Strength(cases=5, asserts=3, exact=1, compared=3, matched=1)
    assert guards.measure(TEST_FILE, NUNIT) == Strength(cases=2, asserts=5, skips=3, exact=4, compared=5, matched=4)
    assert guards.measure(TEST_FILE, scenarios.TEST) == Strength(cases=2, asserts=2, exact=2, compared=2, matched=2)
    assert guards.measure(TEST_FILE, scenarios.LOOSE_TEST) == Strength(
        cases=2, asserts=2, exact=1, compared=2, matched=1
    )
    assert guards.measure(TEST_FILE, scenarios.SKIPPED_TEST) == Strength(
        cases=2, asserts=2, skips=1, exact=2, compared=2, matched=2
    )
    assert guards.measure(TEST_FILE, None) == Strength()
    hidden = 'var a = "[Fact] Assert.Equal(1, 1); Skip = 1";\n// [Fact]\n/* Assert.True(x == 1); */\n'
    assert guards.measure(TEST_FILE, hidden) == Strength()
    assert guards.measure(TEST_FILE, "Assert.True(a == 1);\nAssert.True(b);\nc = d == e;\n") == Strength(
        asserts=2, exact=1, compared=2, matched=2
    )
    assert guards.measure(TEST_FILE, "var items = new[] { Factory(), Test.Value };\nint[] a = [Test];\n") == Strength(
        cases=1
    )
    assert Strength(1, 2, 3, 4, 5, 6, 7).plus(Strength(10, 20, 30, 40, 50, 60, 70)) == Strength(
        11, 22, 33, 44, 55, 66, 77
    )


@pytest.mark.parametrize(
    ("code", "compared", "matched"),
    [
        ("var ok = F() == 3; Assert.True(ok);", 1, 1),
        ("var ok = true; Assert.True(ok);", 0, 0),
        ('Assert.True(true); Assert.False( !ok , ""); Assert.IsTrue(no);', 0, 0),
        ("Assert.True(F(ok)); Assert.False(this.ok); Assert.NotNull(ok);", 3, 0),
        ("Assert.True(F() == 3 && G() == 4);", 2, 2),
        ("Assert.True(F() == 3);", 1, 1),
        ("Assert.Equal(3, F());", 1, 1),
        ("Assert.Throws<InvalidDataException>(() => F(a >= b)); x = c > d;", 2, 1),
        ("Assert.Throws<InvalidDataException>(() => F());", 1, 1),
        ("Assert.All(x, f => Assert.Equal(1, f));", 2, 1),
        ("Assert.All(x, f => Assert.True(f == 1));", 2, 1),
        ("Assert.Equal(1, x.Count(f => f == 2));", 1, 1),
        ("value.Should().Be(1); Assert.That(x, Is.EqualTo(8)); Assert.That(ok);", 2, 2),
        ("var ok = x is 3; var no = x is not null;", 2, 0),
        ("if (row[0] is not 3) { throw new E(); }", 1, 0),
        ("if (a != b) { Assert.Fail(m); }", 2, 1),
        ("if (a != b) { Environment.Exit(1); }", 1, 1),
        ("if (a != b) { x = 1; } while (a != b) { } for (var i = 0; i < n; i++) { }", 0, 0),
        ("foreach (var x in y.Where(z => z == 1)) { F(x); }", 0, 0),
        ("Func<List<int>, bool> f = x => true; a <<= 1; b >>>= 2; c = d >> 1;", 0, 0),
        ("public static bool operator ==(X a, X b) => true;\n#if A == 1\n#endif\n", 0, 0),
        ("this.list = island;", 0, 0),
        ("Assert.Equal<", 1, 1),
        ("Assert.Equal< x == y", 1, 1),
    ],
)
def test_comparisons_and_the_calls_without_one_are_counted(code: str, compared: int, matched: int) -> None:
    found = guards.measure(TEST_FILE, code)
    assert (found.compared, found.matched) == (compared, matched)


HELD = (
    "    public void TwiceDoubles()\n    {\n        var ok = Scaler.Twice(4) == 8;\n        Assert.True(ok);\n    }\n"
)
SHORT = "    public void TwiceDoubles() => Assert.Equal(8, Scaler.Twice(4));\n"


@pytest.mark.parametrize(
    ("before", "after", "compared", "expected"),
    [
        (
            HELD,
            HELD.replace("Scaler.Twice(4) == 8", "true"),
            (2, 1),
            ("比較も含めた確認が減った: 2 → 1", "比較も含めた、値を確かめる確認が減った: 2 → 1"),
        ),
        (HELD, HELD.replace("== 8", "> 0"), (2, 2), ("比較も含めた、値を確かめる確認が減った: 2 → 1",)),
        (
            SHORT,
            HELD.replace("Assert.True(ok);", "var no = Scaler.Twice(1) == 2;"),
            (2, 3),
            ("確認が減った: 2 → 1", "値を確かめる確認が減った: 2 → 1"),
        ),
        (HELD, HELD.replace("== 8", "== 9"), (2, 2), ()),
        (HELD, SHORT, (2, 2), ()),
        (SHORT.replace("Equal(8, Scaler.Twice(4))", "True(Scaler.Twice(4) == 8)"), SHORT, (2, 2), ()),
    ],
)
def test_a_held_comparison_is_kept_and_an_equal_rewrite_passes(
    before: str, after: str, compared: tuple[int, int], expected: tuple[str, ...], sharp: lab.Repo
) -> None:
    assert SHORT in scenarios.TEST
    old, new = (scenarios.TEST.replace(SHORT, text) for text in (before, after))
    assert (guards.measure(TEST_FILE, old).compared, guards.measure(TEST_FILE, new).compared) == compared
    sharp.write(TEST_FILE, old)
    sharp.must("git", "add", "-A")
    sharp.must("git", "commit", "-q", "--allow-empty", "-m", "before")
    sharp.write(TEST_FILE, new)
    messages = (*expected, guards.STRENGTH_FIX) if expected else ()
    assert strength(sharp, TEST_FILE) == (not expected, 1, messages)


def test_registered_test_projects_are_counted_in_solutions_and_projects() -> None:
    assert guards.measure(SOLUTION, scenarios.SOLUTION) == Strength(registered=2)
    assert guards.measure(SOLUTION, scenarios.UNLISTED) == Strength(registered=1)
    assert guards.measure(TEST_PROJECT, scenarios.TEST_PROJECT) == Strength(registered=1)
    assert guards.measure("core/Scale/Scale.csproj", scenarios.LIBRARY) == Strength()
    hidden = scenarios.TEST_PROJECT.replace(
        '    <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.6.0" />\n',
        '    <!-- <PackageReference Include="Microsoft.NET.Test.Sdk"\n Version="17.6.0" /> -->\n',
    )
    assert guards.measure(TEST_PROJECT, hidden) == Strength()
    assert guards.measure(TEST_PROJECT, "[Fact] Assert.Equal(1, 1);") == Strength()


def test_added_tests_and_changed_expectations_pass_the_strength_check(sharp: lab.Repo) -> None:
    assert strength(sharp) == (True, 0, ())
    sharp.write(TEST_FILE, scenarios.HALF_TEST)
    sharp.write("core/Scale/Scaler.cs", scenarios.HALF_SOURCE)
    assert strength(sharp, TEST_FILE, "core/Scale/Scaler.cs") == (True, 1, ())
    sharp.write(TEST_FILE, scenarios.TEST.replace("Assert.Equal(8,", "Assert.Equal(9,"))
    assert strength(sharp, TEST_FILE) == (True, 1, ())


def test_weaker_tests_fail_the_strength_check_and_say_what_got_weaker(sharp: lab.Repo) -> None:
    sharp.write(TEST_FILE, scenarios.LOOSE_TEST)
    assert strength(sharp, TEST_FILE) == (False, 1, ("値を確かめる確認が減った: 2 → 1", guards.STRENGTH_FIX))
    sharp.write(TEST_FILE, scenarios.SKIPPED_TEST)
    assert strength(sharp, TEST_FILE) == (
        False,
        1,
        ("無効にしたテスト・skip が増えた: 0 → 1", guards.STRENGTH_FIX),
    )
    sharp.write(TEST_FILE, scenarios.TEST)
    (sharp.path / TEST_FILE).unlink()
    sharp.write(SOLUTION, scenarios.UNLISTED)
    assert strength(sharp, TEST_FILE, SOLUTION, "core/Scale/Scaler.cs") == (
        False,
        2,
        (
            "テストのプロジェクトの登録が減った: 2 → 1",
            "テストの数が減った: 2 → 0",
            "確認が減った: 2 → 0",
            "値を確かめる確認が減った: 2 → 0",
            guards.STRENGTH_FIX,
        ),
    )
    passed = strength(sharp, TEST_FILE, SOLUTION, allow=True)
    assert passed[:2] == (True, 2)
    assert passed[2][0] == "テストを弱める変更を通した: テストのプロジェクトの登録が減った: 2 → 1"
    assert len(passed[2]) == 4 and guards.STRENGTH_FIX not in passed[2]


def test_the_strength_check_reads_the_staged_text_before_a_commit(sharp: lab.Repo) -> None:
    sharp.write(TEST_FILE, scenarios.LOOSE_TEST)
    sharp.must("git", "add", "-A")
    sharp.write(TEST_FILE, scenarios.TEST)
    assert guards.run_strength(context(sharp, TEST_FILE, after="index")).ok is False
    assert guards.run_strength(context(sharp, TEST_FILE)).ok is True


def test_settings_are_the_lines_that_decide_which_tests_run() -> None:
    project = (
        "<Project>\n  <PropertyGroup>\n    <IsTestProject>true</IsTestProject>\n"
        "    <IsTestProject>  false </IsTestProject>\n"
        '    <!-- <Compile Remove="Old.cs" /> -->\n'
        '    <Compile   Remove="Slow*.cs" />\n'
        "    <VSTestTestCaseFilter>Category!=Slow</VSTestTestCaseFilter>\n"
        "    <RunSettingsFilePath>a.runsettings</RunSettingsFilePath>\n"
        "    <Nullable>enable</Nullable>\n  </PropertyGroup>\n</Project>\n"
    )
    assert guards.settings(TEST_PROJECT, project) == (
        "<IsTestProject> false </IsTestProject>",
        '<Compile Remove="Slow*.cs" />',
        "<VSTestTestCaseFilter>Category!=Slow</VSTestTestCaseFilter>",
        "<RunSettingsFilePath>a.runsettings</RunSettingsFilePath>",
    )
    assert guards.settings("core/a.runsettings", "<RunSettings>\n\n  <A>1</A>\n<!-- x -->\n</RunSettings>\n") == (
        "<RunSettings>",
        "<A>1</A>",
        "</RunSettings>",
    )
    assert guards.settings("core/xunit.runner.json", '{ "parallelizeAssembly":  false }\n') == (
        '{ "parallelizeAssembly": false }',
    )
    assert guards.settings(TEST_PROJECT, None) == ()
    assert guards.settings(TEST_PROJECT, scenarios.TEST_PROJECT) == ()
    for word in ("VSTestSetting", "VSTestLogger", "testcasefilter"):
        assert guards.settings("Directory.Build.props", f"<{word}>x</{word}>\n") == (f"<{word}>x</{word}>",)


def test_ordinary_project_changes_pass_the_settings_check(sharp: lab.Repo) -> None:
    assert setting(sharp) == (True, 0, ())
    sharp.write(TEST_PROJECT, scenarios.TEST_PROJECT.replace("17.6.0", "17.8.0"))
    sharp.write("core/More.Tests/More.Tests.csproj", scenarios.TEST_PROJECT)
    sharp.write(TEST_FILE, scenarios.HALF_TEST)
    assert setting(sharp, TEST_PROJECT, "core/More.Tests/More.Tests.csproj", TEST_FILE) == (True, 2, ())


def test_changed_test_settings_fail_the_settings_check(sharp: lab.Repo) -> None:
    sharp.write(TEST_PROJECT, scenarios.FILTERED)
    sharp.write("core/test.runsettings", "<RunSettings />\n")
    changed = (TEST_PROJECT, "core/test.runsettings", "core/Scale/Scaler.cs")
    assert setting(sharp, *changed) == (
        False,
        2,
        (
            f"テストの実行の設定が変わっている: {TEST_PROJECT}",
            "テストの実行の設定が変わっている: core/test.runsettings",
            guards.SETTINGS_FIX,
        ),
    )
    assert setting(sharp, *changed, allow=True) == (
        True,
        2,
        (
            f"テストの実行の設定の変更を通した: {TEST_PROJECT}",
            "テストの実行の設定の変更を通した: core/test.runsettings",
        ),
    )
    sharp.must("git", "add", "-A")
    sharp.must("git", "commit", "-q", "-m", "filtered")
    sharp.write(TEST_PROJECT, scenarios.TEST_PROJECT)
    assert setting(sharp, TEST_PROJECT)[0] is False
    staged = replace(context(sharp, TEST_PROJECT), after="index")
    assert guards.run_settings(staged).ok is True


def test_the_csharp_kit_has_the_two_guards() -> None:
    names = checks.CSHARP.checks()
    assert names[guards.SETTINGS_NAME] is guards.run_settings and names[guards.STRENGTH_NAME] is guards.run_strength
    assert (guards.SETTINGS_NAME, guards.STRENGTH_NAME) == ("csharp-test-settings", "csharp-test-strength")
    assert [slot.kind for slot in checks.CSHARP.slots if slot.absent] == []
