import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from lab import manual, mutation
from lab import repo as lab
from mechanized_agent_dev import gitio, tools
from mechanized_agent_dev.checks import mutation_tally, python_mutation, python_tests
from mechanized_agent_dev.checks.mutation_tally import Mutant
from mechanized_agent_dev.checks.python_mutation import Trial
from mechanized_agent_dev.model import Config, Context, Part, Result

EVERY_KIND = """\
LIMIT = 3


def judge(value: int, flag: bool, names: list[str]) -> int | None:
    names.append("seen")
    if value == LIMIT and flag:
        return value + 2
    if flag:
        return None
    return 0 if names else 7
"""


def context(repo: lab.Repo, *changed: str, before: str = "HEAD", after: str = "worktree") -> Context:
    config = Config(language="python", protected=())
    return Context(repo.path, config, changed, False, frozenset(), before, after)


def kinds(source: str, lines: frozenset[int] | None = None) -> list[tuple[int, str]]:
    return [(mutant.line, mutant.what) for mutant in python_mutation.mutants("m.py", source, lines)]


def test_every_kind_of_change_is_made_inside_functions_only() -> None:
    found = kinds(EVERY_KIND)
    assert set(found) == {
        (5, "呼び出しの文を消した"),
        (6, "and を or に変えた"),
        (6, "== を != に変えた"),
        (7, "戻り値を None に変えた"),
        (7, "+ を - に変えた"),
        (7, "2 を 3 に変えた"),
        (8, "条件を逆にした"),
        (10, "戻り値を None に変えた"),
        (10, "条件を逆にした"),
        (10, "0 を 1 に変えた"),
        (10, "7 を 8 に変えた"),
    }
    assert len(found) == len(set(found))
    assert [line for line, _ in found] == sorted(line for line, _ in found)


def test_each_change_alters_exactly_the_named_place() -> None:
    found = {mutant.what: mutant.source for mutant in python_mutation.mutants("m.py", EVERY_KIND, frozenset({6, 7}))}
    assert "if value != LIMIT and flag:" in found["== を != に変えた"]
    assert "if value == LIMIT or flag:" in found["and を or に変えた"]
    assert "return value - 2" in found["+ を - に変えた"]
    assert "return value + 3" in found["2 を 3 に変えた"]
    assert found["戻り値を None に変えた"].count("return None") == 2
    assert all(source.endswith("\n") and "LIMIT = 3" in source for source in found.values())


def test_other_comparisons_booleans_and_arithmetic_are_swapped() -> None:
    source = (
        "def f(a: int, b: list[int]) -> bool:\n    a -= 1\n    a = a * 2\n    c = a < 1 or a >= 2\n"
        "    d = a > 3 or a <= 4 or a is None or a is not None or a in b or a not in b or a != 5\n"
        "    while c:\n        return True\n    return d\n"
    )
    assert {what for _, what in kinds(source)} >= {
        "- を + に変えた",
        "* を + に変えた",
        "or を and に変えた",
        "< を >= に変えた",
        ">= を < に変えた",
        "> を <= に変えた",
        "<= を > に変えた",
        "is を is not に変えた",
        "is not を is に変えた",
        "in を not in に変えた",
        "not in を in に変えた",
        "!= を == に変えた",
        "True を False に変えた",
        "条件を逆にした",
    }


def test_only_the_changed_lines_are_touched() -> None:
    assert {line for line, _ in kinds(EVERY_KIND, frozenset({7}))} == {7}
    assert kinds(EVERY_KIND, frozenset({1})) == []
    assert kinds(EVERY_KIND, frozenset()) == []
    assert kinds("def broken(:\n") == []
    assert kinds("def f() -> None:\n    return\n\n\ndef g() -> None:\n    return None\n") == []
    assert kinds("def f() -> int:\n    return 5\n") == [(2, "戻り値を None に変えた"), (2, "5 を 6 に変えた")]


def numbered(count: int, per_line: int = 1) -> list[Mutant]:
    return [Mutant("m.py", line, f"{line}-{depth}", "") for line in range(count) for depth in range(per_line)]


def test_too_many_places_are_thinned_evenly_from_first_to_last() -> None:
    picked = python_mutation.chosen(numbered(28, 2), 10)
    assert [mutant.what for mutant in picked] == [f"{line}-1" for line in (0, 3, 6, 9, 12, 15, 18, 21, 24, 27)]


def test_a_line_gets_only_its_innermost_change_even_when_there_is_room() -> None:
    picked = python_mutation.chosen(numbered(3, 5), 10)
    assert [mutant.what for mutant in picked] == ["0-4", "1-4", "2-4"]
    returned = python_mutation.mutants("m.py", EVERY_KIND, frozenset({7}))
    assert [mutant.what for mutant in python_mutation.chosen(returned, 10)] == ["2 を 3 に変えた"]
    apart = [Mutant("b.py", 1, "b", ""), Mutant("a.py", 1, "a", ""), Mutant("b.py", 1, "c", "")]
    assert [mutant.what for mutant in python_mutation.chosen(apart, 10)] == ["a", "c"]
    assert python_mutation.chosen([], 10) == []
    assert len(python_mutation.chosen(numbered(10), 10)) == 10


def test_changed_lines_come_from_the_diff_and_a_new_file_is_all_changed(bare: lab.Repo) -> None:
    bare.write("calc.py", manual.TRIPLE_MODULE)
    bare.write("other.py", lab.MODULE)
    assert python_mutation.changed_lines(bare.path, "HEAD", None, "calc.py") == frozenset({3, 4, 5, 6})
    assert python_mutation.changed_lines(bare.path, "HEAD", None, "other.py") is None
    start = bare.head()
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "next")
    assert python_mutation.changed_lines(bare.path, start, "HEAD", "calc.py") == frozenset({3, 4, 5, 6})
    assert python_mutation.changed_lines(bare.path, "HEAD", None, "calc.py") == frozenset()
    bare.write("calc.py", manual.TRIPLE_MODULE.replace("value * 3", "value * 4"))
    assert python_mutation.changed_lines(bare.path, "HEAD", None, "calc.py") == frozenset({6})
    assert "@@ -6 +6 @@" in gitio.line_diff(bare.path, "HEAD", None, "calc.py")


def test_scratch_holds_the_worktree_or_the_commit(bare: lab.Repo) -> None:
    bare.write("calc.py", manual.TRIPLE_MODULE)
    bare.write("new.py", "VALUE = 1\n")
    bare.write("deep/inner/one.py", "VALUE = 1\n")
    bare.write("deep/inner/two.py", "VALUE = 2\n")
    with python_mutation.scratch(bare.path, None) as directory:
        assert directory is not None and directory != bare.path
        assert (directory / "deep" / "inner" / "two.py").read_text(encoding="utf-8") == "VALUE = 2\n"
        assert (directory / "calc.py").read_text(encoding="utf-8") == manual.TRIPLE_MODULE
        assert (directory / "new.py").is_file() and (directory / "tests" / "test_calc.py").is_file()
    with python_mutation.scratch(bare.path, "HEAD") as directory:
        assert directory is not None
        assert (directory / "calc.py").read_text(encoding="utf-8") == lab.MODULE
        assert not (directory / "new.py").exists()
    with python_mutation.scratch(bare.path, "no-such-ref") as directory:
        assert directory is None


def test_tests_that_name_the_module_run_first(tmp_path: Path) -> None:
    for name, text in {
        "tests/test_calc.py": "from calc import add\n",
        "tests/test_other.py": "from recalc import add\n",
        "tests/conftest.py": "import calc\n",
        "tests/helper.py": "import calc\n",
        "test_top.py": "import pkg\n",
        "ledger/examples/test_old.py": "import calc\n",
        ".hidden/test_x.py": "import calc\n",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    tests = python_mutation.test_files(tmp_path)
    assert tests == ["test_top.py", "tests/test_calc.py", "tests/test_other.py"]
    assert python_mutation.related(tmp_path, tests, "calc.py") == ["tests/test_calc.py"]
    assert python_mutation.related(tmp_path, tests, "src/pkg/__init__.py") == ["test_top.py"]
    assert python_mutation.related(tmp_path, tests, "src/unknown.py") == []


def test_sources_exclude_tests_project_checks_examples_and_conftest() -> None:
    assert python_mutation.is_source("src/pkg/mod.py") and python_mutation.is_source("calc.py")
    for path in (
        "tests/test_calc.py",
        "test_x.py",
        "checks/no_print.py",
        "ledger/examples/a.py",
        "conftest.py",
        "a.md",
    ):
        assert not python_mutation.is_source(path)


def test_patience_follows_the_time_of_the_last_test_run() -> None:
    assert python_mutation.patience([]) == python_mutation.SLOWEST == 900.0
    assert python_mutation.patience([500.0, 1.0]) == python_mutation.SHORTEST == 60.0
    assert python_mutation.patience([1.0, 100.0]) == 330.0
    assert python_mutation.budget([]) == 900.0
    assert python_mutation.budget([500.0, 1.0]) == 60.0
    assert python_mutation.budget([1.0, 100.0]) == 100.0


@dataclass
class FakePytest:
    codes: list[int | None]
    watched: Path | None = None
    calls: list[tuple[Path, tuple[str, ...], Path | None, float | None]] = field(default_factory=list)
    seen: list[str] = field(default_factory=list)
    output: str = ""

    def __call__(
        self, root: Path, *args: str, source: Path | None = None, timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((root, args, source, timeout))
        if self.watched is not None:
            self.seen.append(self.watched.read_text(encoding="utf-8"))
        code = self.codes.pop(0)
        if code is None:
            raise subprocess.TimeoutExpired("pytest", 1.0)
        return subprocess.CompletedProcess([], code, self.output, "")


def test_a_failing_or_stuck_run_kills_and_an_empty_or_passing_run_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for code, expected in ((0, False), (5, False), (1, True), (2, True), (None, True)):
        fake = FakePytest([code])
        monkeypatch.setattr(tools, "pytest", fake)
        assert python_mutation.test_run(tmp_path, 7.0, "tests/test_a.py")[0] is expected
        assert fake.calls == [(tmp_path, ("-x", "tests/test_a.py"), tmp_path / "src", 7.0)]


def trial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, codes: list[int | None]) -> tuple[Trial, FakePytest]:
    target = tmp_path / "calc.py"
    target.write_text("original\n", encoding="utf-8")
    fake = FakePytest(codes, watched=target)
    monkeypatch.setattr(tools, "pytest", fake)
    return Trial(tmp_path, 5.0), fake


MUTANT = Mutant("calc.py", 1, "x", "changed\n")
NEAR = ("tests/test_calc.py",)


def test_a_change_the_near_tests_catch_is_confirmed_once_on_the_unchanged_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge, fake = trial(tmp_path, monkeypatch, [1, 0, 1])
    assert judge.verdict(MUTANT, NEAR) == python_mutation.KILLED
    assert fake.seen == ["changed\n", "original\n"]
    assert [call[1] for call in fake.calls] == [("-x", *NEAR), ("-x", *NEAR)]
    assert judge.verdict(MUTANT, NEAR) == python_mutation.KILLED
    assert fake.seen == ["changed\n", "original\n", "changed\n"] and fake.codes == []
    assert (tmp_path / "calc.py").read_text(encoding="utf-8") == "original\n"


def test_a_change_only_the_whole_suite_catches_is_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    judge, fake = trial(tmp_path, monkeypatch, [0, 1, 0])
    assert judge.verdict(MUTANT, NEAR) == python_mutation.KILLED
    assert [call[1] for call in fake.calls] == [("-x", *NEAR), ("-x",), ("-x",)]
    assert fake.seen == ["changed\n", "changed\n", "original\n"]


def test_a_change_no_test_catches_is_alive_and_the_file_is_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge, fake = trial(tmp_path, monkeypatch, [0, 0, 0])
    assert judge.verdict(MUTANT, NEAR) == python_mutation.ALIVE
    assert judge.verdict(MUTANT, ()) == python_mutation.ALIVE
    assert [call[1] for call in fake.calls] == [("-x", *NEAR), ("-x",), ("-x",)]
    assert (tmp_path / "calc.py").read_text(encoding="utf-8") == "original\n"


def test_near_tests_that_fail_unchanged_do_not_count_as_catching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge, fake = trial(tmp_path, monkeypatch, [1, 1, 0, 1, 0])
    assert judge.verdict(MUTANT, NEAR) == python_mutation.ALIVE
    assert judge.verdict(MUTANT, NEAR) == python_mutation.ALIVE
    assert fake.seen == ["changed\n", "original\n", "changed\n", "changed\n", "changed\n"]


def test_a_suite_that_fails_unchanged_cannot_judge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    judge, fake = trial(tmp_path, monkeypatch, [1, 1])
    fake.output = "\n".join(f"line {number}" for number in range(20)) + "\nFAILED tests/test_a.py::test_x in 0.52s\n"
    assert judge.verdict(MUTANT, ()) == python_mutation.UNKNOWN
    assert fake.seen == ["changed\n", "original\n"]
    assert judge.trouble == (*(f"line {number}" for number in range(6, 20)), "FAILED tests/test_a.py::test_x")
    assert (tmp_path / "calc.py").read_text(encoding="utf-8") == "original\n"


def test_a_run_that_does_not_end_unchanged_is_reported_as_such(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    judge, _ = trial(tmp_path, monkeypatch, [1, None])
    assert judge.verdict(MUTANT, ()) == python_mutation.UNKNOWN
    assert judge.trouble == (python_mutation.TIMED_OUT,)
    passing, _ = trial(tmp_path, monkeypatch, [1, 0])
    assert passing.verdict(MUTANT, ()) == python_mutation.KILLED and passing.trouble == ()


CAUGHT = "tests/test_calc.py::test_add"
REPORT = (
    "FAILED tests/test_other.py::test_printed - a line a test printed\n"
    "=========================== short test summary info ============================\n"
    f"FAILED {CAUGHT} - assert 5 == 6\n"
    "ERROR tests/test_broken.py\n"
    f"FAILED {CAUGHT} - assert 5 == 6\n"
    "1 failed, 1 error in 0.01s\n"
)
ALONE = ("-x", CAUGHT)


def test_the_tests_that_failed_are_read_from_the_summary_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert python_mutation.failed_tests(REPORT) == (CAUGHT, "tests/test_broken.py")
    assert python_mutation.failed_tests(f"FAILED {CAUGHT} - assert 5 == 6\n") == ()
    assert python_mutation.failed_tests("") == ()
    fake = FakePytest([1], output=REPORT)
    monkeypatch.setattr(tools, "pytest", fake)
    assert python_mutation.test_run(tmp_path, 7.0)[2] == (CAUGHT, "tests/test_broken.py")


def reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, codes: list[int | None]) -> tuple[Trial, FakePytest]:
    judge, fake = trial(tmp_path, monkeypatch, codes)
    fake.output = f"{python_mutation.SUMMARY}\nFAILED {CAUGHT} - assert 5 == 6\n"
    return judge, fake


def test_a_catch_is_confirmed_with_the_failed_test_alone_on_the_unchanged_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge, fake = reported(tmp_path, monkeypatch, [1, 0, 1])
    assert judge.verdict(MUTANT, NEAR) == python_mutation.KILLED
    assert [call[1] for call in fake.calls] == [("-x", *NEAR), ALONE]
    assert fake.seen == ["changed\n", "original\n"]
    assert judge.verdict(MUTANT, NEAR) == python_mutation.KILLED
    assert [call[1] for call in fake.calls] == [("-x", *NEAR), ALONE, ("-x", *NEAR)]
    whole, suite = reported(tmp_path, monkeypatch, [0, 1, 0])
    assert whole.verdict(MUTANT, NEAR) == python_mutation.KILLED
    assert [call[1] for call in suite.calls] == [("-x", *NEAR), ("-x",), ALONE]


def test_a_failed_test_that_fails_alone_unchanged_is_checked_again_with_the_whole_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge, fake = reported(tmp_path, monkeypatch, [1, 1, 0])
    assert judge.verdict(MUTANT, NEAR) == python_mutation.KILLED
    assert [call[1] for call in fake.calls] == [("-x", *NEAR), ALONE, ("-x", *NEAR)]
    assert fake.seen == ["changed\n", "original\n", "original\n"]
    unsound, suite = reported(tmp_path, monkeypatch, [1, 1, 1])
    assert unsound.verdict(MUTANT, ()) == python_mutation.UNKNOWN
    assert [call[1] for call in suite.calls] == [("-x",), ALONE, ("-x",)]
    alive, _ = reported(tmp_path, monkeypatch, [0])
    assert alive.verdict(MUTANT, ()) == python_mutation.ALIVE


REAL_PYTEST = tools.pytest
SPREAD_NOTE = "変え方の候補 4 件: 試した 3、試していない 1(同じ行のほかの変異 1)"
SPREAD_RESULT = Result("mutation", True, 3, (SPREAD_NOTE,))
REAL_SURVIVORS = python_mutation.survivors


@dataclass
class Recorded:
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def __call__(
        self, root: Path, *args: str, source: Path | None = None, timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        return REAL_PYTEST(root, *args, source=source, timeout=timeout)


def test_the_real_test_runner_names_the_failed_test_and_only_that_test_runs_unchanged(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare.write("calc.py", mutation.SPREAD_MODULE)
    bare.write("tests/test_calc.py", manual.TRIPLE_TEST)
    recorded = Recorded()
    monkeypatch.setattr(tools, "pytest", recorded)
    assert python_mutation.run(context(bare, "calc.py", "tests/test_calc.py")) == SPREAD_RESULT
    assert recorded.calls == [("-x",), ("-x", "tests/test_calc.py::test_triple"), ("-x",), ("-x",)]


@dataclass
class Clock:
    now: float = 0.0


def test_changes_are_tried_until_the_time_is_up_and_the_first_is_always_tried() -> None:
    clock = Clock()
    answers = {"0-0": python_mutation.KILLED, "1-0": python_mutation.ALIVE, "2-0": python_mutation.ALIVE}

    def verdict(mutant: Mutant) -> str:
        clock.now += 40.0
        return answers.get(mutant.what, python_mutation.UNKNOWN)

    picked = numbered(4)
    assert python_mutation.survivors(picked, 100.0, verdict, lambda: clock.now) == (3, [picked[1], picked[2]])
    assert python_mutation.survivors(picked, 80.0, verdict, lambda: clock.now) == (3, [picked[1], picked[2]])
    assert python_mutation.survivors(picked, 79.0, verdict, lambda: clock.now) == (2, [picked[1]])
    assert python_mutation.survivors(picked, 0.0, verdict, lambda: clock.now) == (1, [])
    assert python_mutation.survivors(picked, 500.0, verdict, lambda: clock.now) == (4, None)
    assert python_mutation.survivors([], 500.0, verdict, lambda: clock.now) == (0, [])


def test_changes_whose_tests_end_sooner_are_tried_first() -> None:
    spent = {"tests.test_slow": 300.0, "tests.test_quick": 1.0, "tests.test_quick.TestGroup": 2.0, "test_top": 5.0}
    assert python_mutation.cost(("tests/test_quick.py",), spent) == 3.0
    assert python_mutation.cost(("tests/test_quick.py", "test_top.py"), spent) == 8.0
    assert python_mutation.cost(("tests/test_qu.py",), spent) == 0.0
    assert python_mutation.cost((), spent) == 308.0
    slow, whole, quick = Mutant("a.py", 1, "a", ""), Mutant("b.py", 1, "b", ""), Mutant("c.py", 1, "c", "")
    nearby = {"a.py": ("tests/test_slow.py",), "b.py": (), "c.py": ("tests/test_quick.py",)}
    assert python_mutation.cheapest_first([slow, whole, quick], nearby, spent) == [quick, slow, whole]
    assert python_mutation.cheapest_first([slow, whole, quick], nearby, {}) == [slow, whole, quick]


def test_the_light_tests_are_the_quickest_files_within_a_hundredth_of_the_time() -> None:
    spent = {"tests.test_slow": 990.0, "tests.test_quick": 2.0, "tests.test_middle": 8.0, "tests.test_far": 900.0}
    slow, quick, middle = "tests/test_slow.py", "tests/test_quick.py", "tests/test_middle.py"
    assert python_mutation.lightest([slow, middle, quick], spent) == (quick, middle)
    assert python_mutation.lightest([slow, middle, quick], spent | {"tests.test_middle": 9.0}) == (quick,)
    assert python_mutation.lightest([middle, quick], spent) == ()
    assert python_mutation.lightest([slow], spent) == ()
    assert python_mutation.lightest([slow, middle, quick], {}) == ()
    assert python_mutation.lightest([], spent) == ()


LIGHT = ("tests/test_light.py",)


def test_a_change_the_light_tests_catch_does_not_run_the_other_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge, fake = trial(tmp_path, monkeypatch, [1, 0])
    assert judge.verdict(MUTANT, NEAR, LIGHT) == python_mutation.KILLED
    assert [call[1] for call in fake.calls] == [("-x", *LIGHT), ("-x", *LIGHT)]
    assert fake.seen == ["changed\n", "original\n"]


def test_a_change_the_light_tests_miss_still_goes_through_every_other_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge, fake = trial(tmp_path, monkeypatch, [0, 1, 0])
    assert judge.verdict(MUTANT, NEAR, LIGHT) == python_mutation.KILLED
    assert [call[1] for call in fake.calls] == [("-x", *LIGHT), ("-x", *NEAR), ("-x", *NEAR)]
    alive, suite = trial(tmp_path, monkeypatch, [0, 0, 0])
    assert alive.verdict(MUTANT, NEAR, LIGHT) == python_mutation.ALIVE
    assert [call[1] for call in suite.calls] == [("-x", *LIGHT), ("-x", *NEAR), ("-x",)]
    broken, _ = trial(tmp_path, monkeypatch, [1, 1, 0, 0])
    assert broken.verdict(MUTANT, NEAR, LIGHT) == python_mutation.ALIVE


def test_the_light_time_left_out_of_the_limit_is_never_longer_than_the_limit(tmp_path: Path) -> None:
    judge = Trial(tmp_path, 5.0, light_seconds=30.0)
    assert (judge.uncounted(60.0), judge.uncounted(20.0)) == (30.0, 20.0)


LIGHT_TRIPLE_TEST = "from calc import triple\n\n\ndef test_light() -> None:\n    assert triple(2)\n"


def test_a_change_only_the_heavy_file_catches_is_found_and_the_light_time_is_not_counted(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare.write("calc.py", mutation.SPREAD_MODULE)
    bare.write("tests/test_calc.py", manual.TRIPLE_TEST)
    bare.write("tests/test_light.py", LIGHT_TRIPLE_TEST)
    changed = context(bare, "calc.py", "tests/test_calc.py", "tests/test_light.py")
    monkeypatch.setattr(python_mutation, "test_spent", {"tests.test_calc": 100.0, "tests.test_light": 0.5})
    counted = list[float]()

    def survivors(
        picked: list[Mutant], limit: float, verdict: Callable[[Mutant], str], clock: Callable[[], float]
    ) -> tuple[int, list[Mutant] | None]:
        real, started = time.monotonic(), clock()
        found = REAL_SURVIVORS(picked, limit, verdict, clock)
        counted.append((time.monotonic() - real) - (clock() - started))
        return found

    monkeypatch.setattr(python_mutation, "survivors", survivors)
    recorded = Recorded()
    monkeypatch.setattr(tools, "pytest", recorded)
    assert python_mutation.run(changed) == SPREAD_RESULT
    light, whole = ("-x", "tests/test_light.py"), ("-x",)
    assert recorded.calls.count(light) == 3 and recorded.calls.count(whole) == 2
    assert recorded.calls[-2:] == [light, ("-x", "tests/test_light.py::test_light")]
    assert counted[0] > 0.1


def test_time_spent_is_read_per_test_file_from_the_report(tmp_path: Path) -> None:
    report = tmp_path / "junit.xml"
    report.write_text(
        '<testsuites><testsuite tests="3">'
        '<testcase classname="tests.test_a" name="one" time="0.25"/>'
        '<testcase classname="tests.test_a" name="two" time="0.5"/>'
        '<testcase classname="tests.test_b" name="three" time="x"/>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    assert python_tests.spent_by_class(report) == {"tests.test_a": 0.75, "tests.test_b": 0.0}
    assert python_tests.spent_by_class(tmp_path / "missing.xml") == {}
    report.write_text("<broken", encoding="utf-8")
    assert python_tests.spent_by_class(report) == {}


def test_the_test_check_leaves_its_time_for_the_next_check(bare: lab.Repo) -> None:
    python_tests.spent["tests.test_gone"] = 9.0
    assert python_tests.run(context(bare)).ok is True
    assert set(python_tests.spent) == {"tests.test_calc"} and python_tests.spent["tests.test_calc"] >= 0.0
    assert python_tests.seconds[-1] > 0.0


def test_a_run_with_a_time_limit_ends_itself_even_if_nobody_waits_for_it() -> None:
    assert tools.deadline(None) is None
    arm = tools.deadline(1.2)
    assert arm is not None
    arm()
    assert signal.alarm(0) == 2 + tools.GRACE == 32


def test_a_stuck_test_run_is_stopped_at_the_time_limit(bare: lab.Repo) -> None:
    bare.write("tests/test_calc.py", "import time\n\n\ndef test_stuck() -> None:\n    time.sleep(30)\n")
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        tools.pytest(bare.path, timeout=1.0)
    assert time.monotonic() - started < 15.0
    assert python_mutation.test_run(bare.path, 1.0) == (True, (python_mutation.TIMED_OUT,), ())


def test_near_tests_are_skipped_when_they_are_the_whole_suite(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_calc.py").write_text("from calc import add\n", encoding="utf-8")
    assert python_mutation.near(tmp_path, ["tests/test_calc.py"], "calc.py") == ()
    (tmp_path / "tests" / "test_other.py").write_text("VALUE = 1\n", encoding="utf-8")
    tests = ["tests/test_calc.py", "tests/test_other.py"]
    assert python_mutation.near(tmp_path, tests, "calc.py") == ("tests/test_calc.py",)
    assert python_mutation.near(tmp_path, tests, "unknown.py") == ()


def test_places_left_out_by_the_limit_and_by_time_are_said_with_the_reason(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = lab.MODULE + "".join(f"\n\ndef more_{index}() -> int:\n    return {index}\n" for index in range(22))
    bare.write("calc.py", source)
    alive = list[Mutant]()

    def survivors(
        picked: list[Mutant], _limit: float, _verdict: Callable[[Mutant], str], _clock: Callable[[], float]
    ) -> tuple[int, list[Mutant] | None]:
        return len(picked) - 1, list(alive)

    monkeypatch.setattr(python_mutation, "survivors", survivors)
    whole = context(bare, "calc.py")
    note = (
        "変え方の候補 44 件: 試した 19、試していない 25(同じ行のほかの変異 22、1回に試す数の上限を超えた 2、時間切れ 1)"
    )
    assert python_mutation.run(whole) == Result("mutation", True, 19, (note,))
    share = replace(whole, part=Part(1, 3, bare.path / "share", joining=True))
    assert python_mutation.run(share) == Result(
        "mutation",
        True,
        6,
        (
            "変え方の候補は全体で 44 件。この分(1/3)に割り当てた 7 件: 試した 6、試していない 1(時間切れ 1)"
            "。同じ行のほかの変異 22 件は、どの分でも試していない"
            "。1回に試す数の上限を超えた 2 件は、どの分でも試していない",
        ),
    )
    alive.append(Mutant("calc.py", 1, "x", ""))
    assert python_mutation.run(whole).messages[1:] == (note, python_mutation.FIX)


def test_one_reason_alone_is_enough_to_say_the_counts() -> None:
    late, over = (mutation_tally.LATE, 1), mutation_tally.OVER
    assert mutation_tally.tally(numbered(3), 3, 3, (late,), None) == (
        "変え方の候補 3 件: 試した 2、試していない 1(時間切れ 1)",
    )
    assert mutation_tally.tally(numbered(5), 3, 3, (), None) == (
        f"変え方の候補 5 件: 試した 3、試していない 2({over} 2)",
    )
    same = mutation_tally.SAME_LINE
    assert mutation_tally.tally(numbered(3, 2), 3, 3, (), None) == (
        f"変え方の候補 6 件: 試した 3、試していない 3({same} 3)",
    )


def test_nothing_is_said_when_every_place_was_tried_or_there_was_none() -> None:
    assert mutation_tally.tally(numbered(3), 3, 3, ((mutation_tally.LATE, 0),), None) == ()
    assert mutation_tally.tally([], 0, 0, ((mutation_tally.LATE, 0),), Part(0, 3, Path())) == ()


def test_a_weak_test_is_reported_with_the_place_and_the_fix(bare: lab.Repo) -> None:
    bare.write("calc.py", mutation.SPREAD_MODULE)
    bare.write("tests/test_calc.py", mutation.TRUTHY_TEST)
    result = python_mutation.run(context(bare, "calc.py", "tests/test_calc.py"))
    assert (result.name, result.ok, result.count) == ("mutation", False, 3)
    assert result.messages == (
        "コードを変えてもテストが落ちない: calc.py:6 2 を 3 に変えた",
        "コードを変えてもテストが落ちない: calc.py:7 + を - に変えた",
        SPREAD_NOTE,
        python_mutation.FIX,
    )
    assert "1行に1か所、1回に多くて 20 か所" in python_mutation.FIX and "直し方" in python_mutation.FIX
    assert (bare.path / "calc.py").read_text(encoding="utf-8") == mutation.SPREAD_MODULE


def test_a_test_that_checks_the_value_passes_and_counts_the_changes(bare: lab.Repo) -> None:
    bare.write("calc.py", mutation.SPREAD_MODULE)
    bare.write("tests/test_calc.py", manual.TRIPLE_TEST)
    assert python_mutation.run(context(bare, "calc.py", "tests/test_calc.py")) == SPREAD_RESULT
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "next")
    committed = python_mutation.run(context(bare, "calc.py", before="HEAD^", after="head"))
    assert (committed.ok, committed.count) == (True, 3)


def test_nothing_runs_without_a_changed_source_or_a_change_to_make(bare: lab.Repo) -> None:
    bare.write("tests/test_calc.py", mutation.MORE_TEST)
    assert python_mutation.run(context(bare, "tests/test_calc.py")) == Result("mutation", True, 0)
    bare.write("calc.py", lab.MODULE + "\nLIMIT = 3\n")
    assert python_mutation.run(context(bare, "calc.py", "gone.py")) == Result("mutation", True, 0)
    assert python_mutation.run(context(bare, "calc.py", after="head", before="no-such-ref")).ok is True


def test_tests_that_fail_before_any_change_are_reported_as_unable_to_judge(bare: lab.Repo) -> None:
    bare.write("calc.py", manual.TRIPLE_MODULE)
    bare.write("tests/test_calc.py", manual.TRIPLE_TEST.replace("triple(2) == 6", "triple(2) == 7"))
    result = python_mutation.run(context(bare, "calc.py", "tests/test_calc.py"))
    assert (result.ok, result.count, result.messages[-1]) == (False, 1, python_mutation.UNSOUND)
    assert any("test_triple" in line for line in result.messages[:-1]) and len(result.messages) <= 16
    assert "pytest の検査" in python_mutation.UNSOUND and "直し方" in python_mutation.UNSOUND


def test_a_repository_without_a_first_commit_treats_every_line_as_changed(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    repo = lab.Repo(tmp_path, lab.clean_env())
    repo.write("pyproject.toml", lab.PYPROJECT)
    repo.write("calc.py", lab.MODULE)
    repo.write("tests/test_calc.py", "from calc import add\n\n\ndef test_add() -> None:\n    add(2, 3)\n")
    result = python_mutation.run(context(repo, "calc.py"))
    assert (result.ok, result.count) == (False, 1)
    assert len(result.messages) == 3
    assert python_mutation.run(context(repo, "calc.py", after="head")) == Result("mutation", True, 0)
