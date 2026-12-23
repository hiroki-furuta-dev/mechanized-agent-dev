from pathlib import Path

import pytest

from lab import cpp as scenarios
from lab import repo as lab
from mechanized_agent_dev import checks, cpp
from mechanized_agent_dev.checks import cpp_test_first as first
from mechanized_agent_dev.checks.python_test_first import Step
from mechanized_agent_dev.model import Config, Context

SIX = "native/tests/six_test.cpp"
PROJECT = "native/CMakeLists.txt"
HALF = {"native/src/scale.hpp": scenarios.HALF_HEADER, "native/src/scale.cpp": scenarios.HALF_SOURCE}
HALF_TEST = scenarios.TEST.replace("twice(4) == 8", "half(12) == 6")


@pytest.fixture
def native(bare: lab.Repo) -> lab.Repo:
    for relative, text in scenarios.FILES.items():
        bare.write(relative, text)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "native")
    return bare


def context(repo: lab.Repo, *changed: str, before: str = "HEAD") -> Context:
    cpp.built.clear()
    settings = Config(None, (), languages=(("native/", "cpp"),))
    return Context(repo.path, settings, changed, False, frozenset(), before_ref=before, language="cpp")


def judged(repo: lab.Repo, files: dict[str, str], before: str = "HEAD") -> tuple[bool, int, tuple[str, ...]]:
    for relative, text in files.items():
        repo.write(relative, text)
    found = first.run(context(repo, *files, before=before))
    return found.ok, found.count, found.messages


def test_the_tests_of_a_build_are_listed_by_name(native: lab.Repo) -> None:
    build = cpp.build(context(native), "native")
    assert first.listed(build.directory) == {"scale_test", "zero_test"}
    assert first.listed(native.path) == set()
    assert first.passed_on(build.directory, ["zero_test", "scale_test", "absent"]) == ["zero_test", "scale_test"]
    assert first.passed_on(build.directory, ["scale"]) == []
    assert first.passed_on(native.path, ["scale_test"]) == []


def test_a_case_passes_by_its_status_and_the_absence_of_trouble(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = (
        '<testsuite><testcase name="plain" status="run" />'
        '<testcase name="rich" status="run"><properties /><system-out /><system-err /><other /></testcase>'
        '<testcase name="failed" status="fail"><failure /></testcase>'
        '<testcase name="odd" status="run"><failure /></testcase>'
        '<testcase name="broken" status="run"><error /></testcase>'
        '<testcase name="skipped" status="run"><skipped /></testcase>'
        '<testcase name="disabled" status="disabled" /></testsuite>'
    )

    def run(arguments: list[str], _cwd: Path) -> tuple[int, tuple[str, ...]]:
        Path(arguments[-1]).write_text(report, encoding="utf-8")
        return 0, ()

    monkeypatch.setattr(cpp, "run", run)
    names = ["rich", "plain", "failed", "odd", "broken", "skipped", "disabled", "absent"]
    assert first.passed_on(tmp_path, names) == ["rich", "plain"]


def test_only_tests_that_ran_and_did_not_fail_count_as_passed(native: lab.Repo) -> None:
    native.write("native/src/scale.cpp", scenarios.WRONG)
    build = cpp.build(context(native), "native")
    assert first.passed_on(build.directory, ["scale_test", "zero_test"]) == ["zero_test"]


def test_changed_files_are_carried_into_the_earlier_tree(tmp_path: Path) -> None:
    (tmp_path / "after/deep").mkdir(parents=True)
    (tmp_path / "before").mkdir()
    (tmp_path / "after/deep/a.cpp").write_text("new", encoding="utf-8")
    (tmp_path / "before/kept.cpp").write_text("old", encoding="utf-8")
    first.carried(tmp_path / "after", tmp_path / "before", ["deep/a.cpp", "kept.cpp", "gone.cpp"])
    assert (tmp_path / "before/deep/a.cpp").read_text(encoding="utf-8") == "new"
    assert (tmp_path / "before/kept.cpp").read_text(encoding="utf-8") == "old"
    assert not (tmp_path / "before/gone.cpp").exists()


def test_a_new_test_that_needs_the_change_passes_the_check(native: lab.Repo) -> None:
    assert judged(native, {PROJECT: scenarios.THIRD, SIX: HALF_TEST, **HALF}) == (True, 1, ())


def test_a_new_test_that_passes_without_the_change_fails_the_check(native: lab.Repo) -> None:
    ok, count, messages = judged(native, {PROJECT: scenarios.THIRD, SIX: scenarios.SIX_TEST, **HALF})
    assert (ok, count) == (False, 1)
    assert messages == ("新しいテストが、変更の前のコードでも通る(まだ commit していない変更): six_test", first.FIX)


def test_changes_without_both_a_test_and_a_source_are_not_examined(native: lab.Repo) -> None:
    assert judged(native, {PROJECT: scenarios.THIRD, SIX: scenarios.SIX_TEST}) == (True, 0, ())
    native.must("git", "checkout", "-q", "--", ".")
    (native.path / SIX).unlink()
    assert judged(native, HALF) == (True, 0, ())
    assert judged(native, {"native/tests/scale_test.cpp": scenarios.HALF_TEST, **HALF}) == (True, 0, ())


def test_each_commit_since_the_base_is_examined_on_its_own(native: lab.Repo) -> None:
    base = native.head()
    for relative, text in {PROJECT: scenarios.THIRD, SIX: scenarios.SIX_TEST, **HALF}.items():
        native.write(relative, text)
    native.must("git", "add", "-A")
    native.must("git", "commit", "-q", "-m", "together")
    commit = native.head()
    found = first.run(context(native, before=base))
    assert (found.ok, found.count) == (False, 1)
    assert found.messages[0] == f"新しいテストが、変更の前のコードでも通る(commit {commit[:7]}): six_test"


def test_a_removed_test_offsets_a_new_one(native: lab.Repo) -> None:
    renamed = scenarios.PROJECT.replace("add_test(NAME zero_test", "add_test(NAME none_test")
    assert judged(native, {PROJECT: renamed, "native/tests/zero_test.cpp": scenarios.ZERO_TEST + "\n", **HALF}) == (
        True,
        1,
        (),
    )


def test_a_step_outside_the_language_or_without_tools_is_skipped(
    native: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {PROJECT: scenarios.THIRD, SIX: scenarios.SIX_TEST, **HALF}
    for relative, text in files.items():
        native.write(relative, text)
    found = context(native, *files)
    step = Step("HEAD", None, tuple(files))
    assert first.examine(found, step) == (1, ["six_test"], 0)
    assert first.examine(found, Step("HEAD", None, ("other/tests/a_test.cpp", "other/a.cpp"))) == (0, [], 0)
    assert first.examine(found, Step("no-such-ref", None, tuple(files))) == (0, [], 0)

    def without_ctest(name: str) -> str | None:
        return None if name == "ctest" else "present"

    monkeypatch.setattr(cpp, "tool", without_ctest)
    assert first.examine(found, step) == (0, [], 0)


def test_the_cpp_kit_has_the_test_first_check() -> None:
    assert checks.CPP.checks()[first.NAME] is first.run and first.NAME == "cpp-test-first"
    assert [slot.kind for slot in checks.CPP.slots if slot.absent] == []
