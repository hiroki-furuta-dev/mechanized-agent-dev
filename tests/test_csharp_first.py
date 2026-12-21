from pathlib import Path

import pytest

from lab import csharp as scenarios
from lab import repo as lab
from mechanized_agent_dev import checks, csharp
from mechanized_agent_dev.checks import csharp_test_first as first
from mechanized_agent_dev.checks.python_test_first import Step
from mechanized_agent_dev.model import Config, Context

SOLUTION = "core/Demo.sln"
SOURCE = "core/Scale/Scaler.cs"
TEST = "core/Scale.Tests/ScalerTests.cs"
DOUBLES = "Scale.Tests.ScalerTests.TwiceDoubles"
ZERO = "Scale.Tests.ScalerTests.TwiceKeepsZero"
THREE = "Scale.Tests.ScalerTests.TwiceOfThree"
HALF = "Scale.Tests.ScalerTests.HalfRoundsDown"
REPORT = (
    '<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Results>'
    '<UnitTestResult testName="a.One" outcome="Passed" /><UnitTestResult testName="a.Two" outcome="Failed" />'
    '<UnitTestResult testName="a.Row(x: 1)" outcome="Passed" /><UnitTestResult testName="a.Skip" outcome="NotExecuted" />'
    "</Results></TestRun>"
)


@pytest.fixture
def sharp(bare: lab.Repo) -> lab.Repo:
    for relative, text in scenarios.FILES.items():
        bare.write(relative, text)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "sharp")
    return bare


def context(repo: lab.Repo, *changed: str, before: str = "HEAD") -> Context:
    csharp.built.clear()
    settings = Config(None, (), languages=(("core/", "csharp"),))
    return Context(repo.path, settings, changed, False, frozenset(), before_ref=before, language="csharp")


def judged(repo: lab.Repo, files: dict[str, str], before: str = "HEAD") -> tuple[bool, int, tuple[str, ...]]:
    for relative, text in files.items():
        repo.write(relative, text)
    found = first.run(context(repo, *files, before=before))
    return found.ok, found.count, found.messages


def test_test_names_are_read_from_the_listing_of_each_project() -> None:
    lines = (
        "Test run for /x/A.dll (.NETCoreApp,Version=v8.0)",
        "    not a test",
        first.HEADING,
        "    a.One",
        "    a.Row(x: 1, y: 2)",
        "",
        "    after a blank line",
        "Test run for /x/B.dll",
        f"  {first.HEADING}  ",
        "    b.Two",
        "No more",
        "    stray",
    )
    assert first.names(lines) == {"a.One", "a.Row(x: 1, y: 2)", "b.Two"}
    assert first.names(()) == first.names(("    a.One",)) == set()


def test_outcomes_are_read_from_every_report_and_a_failure_is_kept(tmp_path: Path) -> None:
    assert first.outcomes(tmp_path) == {}
    (tmp_path / "a.trx").write_text(REPORT, encoding="utf-8")
    (tmp_path / "b.trx").write_text(
        REPORT.replace('"a.Two" outcome="Failed"', '"a.Two" outcome="Passed"').replace(
            '"a.One" outcome="Passed"', '"a.One" outcome="Failed"'
        ),
        encoding="utf-8",
    )
    (tmp_path / "c.trx").write_text("not xml", encoding="utf-8")
    (tmp_path / "d.xml").write_text(REPORT.replace("a.One", "a.Other"), encoding="utf-8")
    assert first.outcomes(tmp_path) == {
        "a.One": "Failed",
        "a.Two": "Failed",
        "a.Row(x: 1)": "Passed",
        "a.Skip": "NotExecuted",
    }


def test_changed_files_are_carried_into_the_earlier_tree(tmp_path: Path) -> None:
    (tmp_path / "after/deep").mkdir(parents=True)
    (tmp_path / "before").mkdir()
    (tmp_path / "after/deep/A.cs").write_text("new", encoding="utf-8")
    (tmp_path / "before/Kept.cs").write_text("old", encoding="utf-8")
    (tmp_path / "after/Top.cs").write_text("top", encoding="utf-8")
    (tmp_path / "after/far/down").mkdir(parents=True)
    (tmp_path / "after/far/down/B.cs").write_text("far", encoding="utf-8")
    first.carried(
        tmp_path / "after", tmp_path / "before", ["deep/A.cs", "Kept.cs", "Gone.cs", "Top.cs", "far/down/B.cs"]
    )
    assert (tmp_path / "before/far/down/B.cs").read_text(encoding="utf-8") == "far"
    assert (tmp_path / "before/Top.cs").read_text(encoding="utf-8") == "top"
    assert (tmp_path / "before/deep/A.cs").read_text(encoding="utf-8") == "new"
    assert (tmp_path / "before/Kept.cs").read_text(encoding="utf-8") == "old"
    assert not (tmp_path / "before/Gone.cs").exists()


def test_the_tests_of_a_build_are_listed_and_only_passing_ones_count(sharp: lab.Repo) -> None:
    sharp.write(SOURCE, scenarios.WRONG)
    build = csharp.build(context(sharp), SOLUTION)
    assert build.ok and first.listed(sharp.path, SOLUTION, build) == {DOUBLES, ZERO}
    assert first.listed(sharp.path, "core/Absent.sln", build) == set()
    assert first.passed_on(sharp.path, SOLUTION, build, [ZERO, DOUBLES, "Absent"]) == [ZERO]


def test_a_new_test_must_fail_on_the_code_before_the_change(sharp: lab.Repo) -> None:
    assert judged(sharp, {SOURCE: scenarios.HALF_SOURCE, TEST: scenarios.HALF_TEST}) == (True, 1, ())
    ok, count, messages = judged(sharp, {SOURCE: scenarios.HALF_SOURCE, TEST: scenarios.SIX_TEST})
    assert (ok, count) == (False, 1)
    assert messages == (f"新しいテストが、変更の前のコードでも通る(まだ commit していない変更): {THREE}", first.FIX)


def faked(
    monkeypatch: pytest.MonkeyPatch, repo: lab.Repo, earlier: set[str], current: set[str], passing: set[str], ok: bool
) -> None:
    def assemble(root: Path, _target: str) -> csharp.Build:
        return csharp.Build(root, ok, ())

    def build(found: Context, _target: str) -> csharp.Build:
        return csharp.Build(found.root, True, ())

    def listed(root: Path, _target: str, _build: csharp.Build) -> set[str]:
        return set(current) if root == repo.path else set(earlier)

    def passed_on(_root: Path, _target: str, _build: csharp.Build, wanted: list[str]) -> list[str]:
        return [name for name in wanted if name in passing]

    monkeypatch.setattr(csharp, "assemble", assemble)
    monkeypatch.setattr(csharp, "build", build)
    monkeypatch.setattr(first, "listed", listed)
    monkeypatch.setattr(first, "passed_on", passed_on)


def test_new_tests_are_weighed_against_the_tests_that_went_away(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {SOURCE: scenarios.HALF_SOURCE, TEST: scenarios.SIX_TEST}
    nothing = "Scale.Tests.ScalerTests.TwiceKeepsNothing"
    faked(monkeypatch, sharp, {DOUBLES, ZERO}, {DOUBLES, nothing, THREE}, {nothing, THREE}, True)
    assert judged(sharp, files) == (
        False,
        2,
        (
            f"新しいテストが、変更の前のコードでも通る(まだ commit していない変更): {nothing}",
            f"新しいテストが、変更の前のコードでも通る(まだ commit していない変更): {THREE}",
            "(同じ変更で無くなったテストは 1 件で、通った新しいテストのほうが多い)",
            first.FIX,
        ),
    )
    faked(monkeypatch, sharp, {DOUBLES, ZERO}, {DOUBLES, ZERO}, {DOUBLES, ZERO}, True)
    assert judged(sharp, files) == (True, 0, ())
    faked(monkeypatch, sharp, {DOUBLES, ZERO}, {DOUBLES, nothing}, {nothing}, True)
    assert judged(sharp, files) == (True, 1, ())
    faked(monkeypatch, sharp, {DOUBLES, ZERO}, {DOUBLES, ZERO, THREE}, {THREE}, False)
    assert judged(sharp, files) == (True, 1, ())
    faked(monkeypatch, sharp, {DOUBLES, ZERO}, {DOUBLES, ZERO, THREE}, {THREE}, True)
    assert judged(sharp, files)[:2] == (False, 1)


def test_each_commit_since_the_base_is_examined_on_its_own(sharp: lab.Repo) -> None:
    base = sharp.head()
    sharp.write(SOURCE, scenarios.HALF_SOURCE)
    sharp.write(TEST, scenarios.SIX_TEST)
    sharp.must("git", "add", "-A")
    sharp.must("git", "commit", "-q", "-m", "together")
    commit = sharp.head()
    found = first.run(context(sharp, before=base))
    assert (found.ok, found.count) == (False, 1)
    assert found.messages[0] == f"新しいテストが、変更の前のコードでも通る(commit {commit[:7]}): {THREE}"


def test_a_step_without_both_a_test_and_a_source_or_without_the_sdk_is_skipped(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(root: Path, target: str) -> csharp.Build:
        raise AssertionError(f"built {target} in {root}")

    monkeypatch.setattr(csharp, "assemble", never)
    assert judged(sharp, {TEST: scenarios.SIX_TEST}) == (True, 0, ())
    sharp.must("git", "checkout", "-q", "--", ".")
    assert judged(sharp, {SOURCE: scenarios.HALF_SOURCE}) == (True, 0, ())
    found = context(sharp, SOURCE, TEST)
    assert first.examine(found, Step("HEAD", None, ("other/Tests/ATests.cs", "other/A.cs"))) == (0, [], 0)
    assert first.examine(found, Step("HEAD", None, (TEST, "core/Scale.Tests/Scale.Tests.csproj"))) == (0, [], 0)
    assert first.examine(found, Step("HEAD", None, (SOURCE, "core/Scale/Other.cs"))) == (0, [], 0)

    def nowhere() -> str | None:
        return None

    monkeypatch.setattr(csharp, "tool", nowhere)
    assert first.examine(found, Step("HEAD", None, (SOURCE, TEST))) == (0, [], 0)


def test_a_step_whose_trees_cannot_be_read_or_built_is_skipped(sharp: lab.Repo) -> None:
    sharp.write(SOURCE, scenarios.HALF_SOURCE)
    sharp.write(TEST, scenarios.SIX_TEST)
    found = context(sharp, SOURCE, TEST)
    assert first.examine(found, Step("no-such-ref", None, (SOURCE, TEST))) == (0, [], 0)
    sharp.write(SOURCE, scenarios.UNUSED)
    assert first.examine(context(sharp, SOURCE, TEST), Step("HEAD", None, (SOURCE, TEST))) == (0, [], 0)
    (sharp.path / SOLUTION).unlink()
    (sharp.path / "core/Scale/Scale.csproj").unlink()
    (sharp.path / "core/Scale.Tests/Scale.Tests.csproj").unlink()
    assert first.examine(context(sharp, SOURCE, TEST), Step("HEAD", None, (SOURCE, TEST))) == (0, [], 0)


def test_the_build_of_the_run_is_reused_for_changes_not_yet_committed(sharp: lab.Repo) -> None:
    sharp.write(SOURCE, scenarios.HALF_SOURCE)
    sharp.write(TEST, scenarios.SIX_TEST)
    found = context(sharp, SOURCE, TEST)
    csharp.built[(sharp.path, SOLUTION)] = csharp.Build(sharp.path, False, ())
    assert first.examine(found, Step("HEAD", None, (SOURCE, TEST))) == (0, [], 0)
    csharp.built.clear()


def test_the_csharp_kit_has_the_test_first_check() -> None:
    assert checks.CSHARP.checks()[first.NAME] is first.run and first.NAME == "csharp-test-first"
    assert [slot.kind for slot in checks.CSHARP.slots if slot.absent] == ["mutation"]
