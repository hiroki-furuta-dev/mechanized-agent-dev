import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from lab import cpp as scenarios
from lab import repo as lab
from mechanized_agent_dev import checks, cpp
from mechanized_agent_dev.checks import cpp_mutation as mutation
from mechanized_agent_dev.checks.mutation_tally import ENTRUSTED_FIX, Mutant
from mechanized_agent_dev.model import Config, Context, Remote, Result

HEADER = "native/src/scale.hpp"
SOURCE = "native/src/scale.cpp"
TEST = "native/tests/scale_test.cpp"
SPLIT_SOURCE = (
    scenarios.SOURCE
    + "\nint bounded(int value) {\n    if (value > 100) {\n        return 100;\n    }\n    return value + 0;\n}\n"
)
BOUNDED = {HEADER: scenarios.BOUNDED_HEADER, SOURCE: SPLIT_SOURCE}
SPLIT_NOTE = "変え方の候補 5 件: 試した 3、試していない 2(同じ行のほかの変異 2)"


@pytest.fixture
def native(bare: lab.Repo) -> lab.Repo:
    for relative, text in scenarios.FILES.items():
        bare.write(relative, text)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "native")
    return bare


def context(repo: lab.Repo, *changed: str, after: str = "worktree") -> Context:
    cpp.built.clear()
    settings = Config(None, (), languages=(("native/", "cpp"),))
    return Context(repo.path, settings, changed, False, frozenset(), after=after, language="cpp")


def judged(repo: lab.Repo, files: dict[str, str]) -> tuple[bool, int, tuple[str, ...]]:
    for relative, text in files.items():
        repo.write(relative, text)
    found = mutation.run(context(repo, *files))
    return found.ok, found.count, found.messages


def changes(source: str, lines: frozenset[int] | None = None) -> list[tuple[int, str, str]]:
    found = mutation.mutants("a.cpp", source, lines)
    return [(mutant.line, mutant.what, mutant.source) for mutant in found]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("bool f(int a) { return a == 1; }\n", ["== を != に変えた", "1 を 2 に変えた"]),
        ("bool f(int a) { return a != b; }\n", ["!= を == に変えた"]),
        ("bool f() { return a <= b && c >= d; }\n", ["<= を > に変えた", "&& を || に変えた", ">= を < に変えた"]),
        ("bool f() { return a < b || c > d; }\n", ["< を >= に変えた", "|| を && に変えた", "> を <= に変えた"]),
        ("int f() { return a + b - c * d; }\n", ["+ を - に変えた", "- を + に変えた", "* を + に変えた"]),
        (
            "bool f() { return true; }\nbool g() { return false; }\n",
            ["true を false に変えた", "false を true に変えた"],
        ),
        ("int f() { return 10; }\n", ["10 を 11 に変えた"]),
        ("double f() { return 1.5 + 0x10 + 1'000 + 2e3 + 7u; }\n", ["+ を - に変えた"] * 4),
        ("std::vector<int> f(Box<T> *p) { return p->all(); }\n", []),
        ("int f(int *p) { return -*p; }\nint g() { return a<b; }\n", []),
        ("#include <vector>\n#if A == 1\n#define B 2\n", []),
        ('auto s = "a == b && 1 + 2"; // c != d\n/* e < f */\n', []),
        ("auto f = truely + falsehood;\n", ["+ を - に変えた"]),
        ("int a3 = b4;\n", []),
        ("a <=> b; x <<= 1; y >>= 2; z->w;\n", ["1 を 2 に変えた", "2 を 3 に変えた"]),
    ],
)
def test_operators_and_whole_numbers_in_code_are_changed_one_at_a_time(source: str, expected: list[str]) -> None:
    assert [what for _line, what, _text in changes(source)] == expected


def test_each_mutant_changes_one_place_and_knows_its_line() -> None:
    source = 'int f(int a) {\n    auto s = "==";\n    return a == 1 ? 2 : 3;\n}\n'
    assert changes(source) == [
        (3, "== を != に変えた", source.replace("a == 1", "a != 1")),
        (3, "1 を 2 に変えた", source.replace("== 1 ?", "== 2 ?")),
        (3, "2 を 3 に変えた", source.replace("? 2 :", "? 3 :")),
        (3, "3 を 4 に変えた", source.replace(": 3;", ": 4;")),
    ]
    assert changes(source, frozenset({1, 2, 4})) == []
    assert len(changes(source, frozenset({3}))) == 4
    assert [(line, what) for line, what, _text in changes("\nint a = 1;\n#define B 2\nint c = 3;\n")] == [
        (2, "1 を 2 に変えた"),
        (4, "3 を 4 に変えた"),
    ]
    spread = "int a = 1;\nint b = 2;\nint c = 3;\n"
    assert [line for line, _what, _text in changes(spread, frozenset({1, 3}))] == [1, 3]
    assert mutation.mutants("x/y.hpp", "int a = 9;\n", None) == [
        Mutant("x/y.hpp", 1, "9 を 10 に変えた", "int a = 10;\n")
    ]


def test_literals_and_comments_are_masked_without_moving_anything() -> None:
    source = "int a = 12; // x\nauto s = \"q\";\n/* two\nlines */ char c = 'c';\n"
    code, numbers = mutation.masked(source)
    assert code == "int a = 12;     \nauto s =    ;\n      \n         char c =    ;\n"
    assert len(code) == len(source) and numbers == [(8, 10)]


def test_sources_are_the_files_that_are_not_tests() -> None:
    assert mutation.is_source("native/src/scale.cpp") and mutation.is_source("native/src/scale.hpp")
    assert not mutation.is_source("native/tests/scale_test.cpp") and not mutation.is_source("native/CMakeLists.txt")
    assert mutation.inside("native/src/a.cpp", "native") and mutation.inside("a.cpp", ".")
    assert not mutation.inside("native2/a.cpp", "native") and not mutation.inside("other/a.cpp", "native")


def test_a_change_whose_tests_pin_every_place_passes(native: lab.Repo) -> None:
    assert judged(native, {**BOUNDED, TEST: scenarios.BOUNDED_TEST}) == (True, 3, (SPLIT_NOTE,))
    assert (native.path / SOURCE).read_text(encoding="utf-8") == SPLIT_SOURCE


def test_a_place_the_tests_do_not_pin_fails_with_its_line(native: lab.Repo) -> None:
    assert judged(native, {**BOUNDED, TEST: scenarios.BOUNDED_LOW_TEST}) == (
        False,
        3,
        (
            f"コードを変えてもテストが落ちない: {SOURCE}:6 100 を 101 に変えた",
            f"コードを変えてもテストが落ちない: {SOURCE}:7 100 を 101 に変えた",
            SPLIT_NOTE,
            mutation.FIX,
        ),
    )
    native.must("git", "add", "-A")
    staged = mutation.run(context(native, HEADER, SOURCE, TEST, after="index"))
    assert (staged.ok, staged.count) == (False, 3)
    native.must("git", "commit", "-q", "--no-verify", "-m", "bounded")
    assert judged(native, {TEST: scenarios.BOUNDED_TEST}) == (True, 0, ())
    again = SPLIT_SOURCE.replace("return 100;", "return 99 + 1;").replace("value + 0", "value - 0")
    same = "変え方の候補 5 件: 試した 2、試していない 3(同じ行のほかの変異 3)"
    assert judged(native, {SOURCE: again}) == (True, 2, (same,))


def entrusting(repo: lab.Repo) -> Result:
    given = context(repo, HEADER, SOURCE, TEST)
    remote = Remote("engine", ("native/",), "engine.json", (SOURCE,))
    return mutation.run(replace(given, config=replace(given.config, remote=(remote,))))


def test_an_entrusted_file_passes_only_while_no_local_test_catches_a_change(native: lab.Repo) -> None:
    counts = f"別の機械(engine)に任せると宣言したファイル {SOURCE}: 変え方の候補 5 件、試した 3 件、生き残り "
    places = [f"{SOURCE}:{line} 100 を 101 に変えた" for line in (6, 7)]
    called = scenarios.TEST.replace("return twice(4)", "bounded(5);\n    return twice(4)")
    assert judged(native, {**BOUNDED, TEST: called})[:2] == (False, 3)
    assert entrusting(native) == Result(
        mutation.NAME,
        True,
        3,
        (
            f"{counts}3 件。別の機械(engine)に任せた: {places[0]}、{places[1]}、{SOURCE}:9 0 を 1 に変えた"
            "(値を変えると気づくかは確かめていない)",
            SPLIT_NOTE,
        ),
    )
    native.write(TEST, scenarios.BOUNDED_LOW_TEST)
    assert entrusting(native) == Result(
        mutation.NAME,
        False,
        3,
        (
            *(f"コードを変えてもテストが落ちない: {place}" for place in places),
            f"{counts}2 件。手元のテストが 1 件を落とした(手元で確かめられる)ので、任せずに不合格にする",
            SPLIT_NOTE,
            ENTRUSTED_FIX,
        ),
    )


def test_places_that_do_not_build_when_changed_are_not_counted(native: lab.Repo) -> None:
    source = scenarios.SOURCE + "\nstatic_assert(2 == 2);\nint three() { return 3; }\n"
    header = scenarios.HEADER + "int three();\n"
    test = scenarios.TEST.replace("twice(4) == 8", "twice(4) == 8 && three() == 3")
    assert judged(native, {HEADER: header, SOURCE: source, TEST: test}) == (
        True,
        1,
        ("変え方の候補 4 件: 試した 1、試していない 3(同じ行のほかの変異 2、変えるとビルドできない 1)",),
    )


def test_a_mutant_that_never_ends_is_stopped_and_counts_as_killed(native: lab.Repo) -> None:
    source = (
        scenarios.SOURCE
        + "\nint count(int upto) {\n    int n = 0;\n    while (n < upto) {\n        n += 1;\n    }\n    return n;\n}\n"
    )
    header = scenarios.HEADER + "int count(int upto);\n"
    test = scenarios.TEST.replace("twice(4) == 8", "twice(4) == 8 && count(3) == 3 && count(0) == 0")
    ok, count, messages = judged(native, {HEADER: header, SOURCE: source, TEST: test})
    assert (ok, messages) == (True, ()) and count == 3


def test_changes_that_cannot_be_examined_pass_with_zero(native: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    assert judged(native, {TEST: scenarios.BOUNDED_TEST}) == (True, 0, ())
    assert mutation.run(context(native, "other/a.cpp")).count == 0
    unbuildable = "変え方の候補 2 件: 試した 0、試していない 2(変える前のコードをビルドできない 2)"
    assert judged(native, {SOURCE: scenarios.UNUSED}) == (True, 0, (unbuildable,))

    def without_ctest(name: str) -> str | None:
        return None if name == "ctest" else "present"

    monkeypatch.setattr(cpp, "tool", without_ctest)
    assert judged(native, {**BOUNDED, TEST: scenarios.BOUNDED_LOW_TEST}) == (True, 0, ())


def test_a_change_whose_tests_already_fail_cannot_be_examined_and_fails(native: lab.Repo) -> None:
    wrong = scenarios.SOURCE.replace("value + value", "value * 3")
    assert judged(native, {SOURCE: wrong}) == (False, 0, (mutation.unsound("ctest"),))


@pytest.mark.parametrize(
    ("header", "test"),
    [
        ('#include "local.hpp"\n', scenarios.BOUNDED_TEST),
        (
            "#include <fstream>\n#include <string>\n",
            scenarios.BOUNDED_TEST.replace(
                "twice(4) == 8", 'twice(4) == 8 && std::ifstream(std::string(__FILE__) + ".local").good()'
            ),
        ),
    ],
)
def test_a_copy_without_the_files_git_ignores_fails_though_the_real_tree_passes(
    header: str, test: str, native: lab.Repo
) -> None:
    native.write(".gitignore", "local.hpp\n*.local\n")
    native.write("native/tests/local.hpp", "#pragma once\n")
    native.write(TEST + ".local", "here\n")
    files = {**BOUNDED, TEST: header + test}
    found = judged(native, files)
    assert checks.CPP.checks()["ctest"](context(native, *files)).ok is True
    assert found == (False, 0, (mutation.unsound("ctest"),))
    assert "ctest の検査" in found[2][0]


def test_only_projects_that_hold_mutants_and_build_are_examined(
    native: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    built, asked = list[str](), list[str]()

    def projects(_context: Context) -> tuple[str, ...]:
        return "far", "native", "."

    def build(found: Context, home: str) -> cpp.Build:
        built.append(home)
        return cpp.Build(found.root, home == ".", ())

    def survivors(_directory: Path, home: str, picked: list[Mutant]) -> tuple[list[Mutant], list[Mutant]]:
        asked.append(home)
        return picked[:2], []

    monkeypatch.setattr(cpp, "projects", projects)
    monkeypatch.setattr(cpp, "build", build)
    monkeypatch.setattr(mutation, "survivors", survivors)
    note = "変え方の候補 5 件: 試した 2、試していない 3(同じ行のほかの変異 2、変えるとビルドできない 1)"
    assert judged(native, BOUNDED) == (True, 2, (note,))
    assert built == ["native", "."] and asked == ["."]


def test_places_over_the_limit_are_counted_with_the_places_tried(
    native: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = scenarios.SOURCE + "".join(f"\nint more{index}() {{ return {index}; }}\n" for index in range(22))

    def build(found: Context, _home: str) -> cpp.Build:
        return cpp.Build(found.root, True, ())

    def survivors(_directory: Path, _home: str, picked: list[Mutant]) -> tuple[list[Mutant], list[Mutant]]:
        return picked[1:19], picked[:1]

    monkeypatch.setattr(cpp, "build", build)
    monkeypatch.setattr(mutation, "survivors", survivors)
    ok, count, messages = judged(native, {SOURCE: source})
    assert (ok, count) == (False, 19) and messages[1:] == (
        "変え方の候補 22 件: 試した 19、試していない 3(1回に試す数の上限を超えた 2、変えるとビルドできない 1)",
        mutation.FIX,
    )


def test_the_cpp_kit_has_every_kind_of_check() -> None:
    assert checks.CPP.checks()[mutation.NAME] is mutation.run and mutation.NAME == "cpp-mutation"
    assert [slot.kind for slot in checks.CPP.slots if slot.absent] == []
    assert Path(mutation.__file__).name == "cpp_mutation.py" and mutation.LIMIT == 20


def test_a_test_run_is_timed_and_given_its_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = list[tuple[list[str], Path]]()
    clock = iter([100.0, 107.5, 200.0, 200.25])
    codes = iter([0, 8])

    def run(arguments: list[str], cwd: Path) -> tuple[int, tuple[str, ...]]:
        calls.append((arguments, cwd))
        return next(codes), ()

    def tick() -> float:
        return next(clock)

    def tool(name: str) -> str:
        return f"/bin/{name}"

    monkeypatch.setattr(cpp, "run", run)
    monkeypatch.setattr(cpp, "tool", tool)
    monkeypatch.setattr(time, "monotonic", tick)
    assert mutation.tests_pass(tmp_path, 60) == (True, 7.5)
    assert mutation.tests_pass(tmp_path, 12) == (False, 0.25)
    assert calls == [
        (["/bin/ctest", "--test-dir", str(tmp_path), "--timeout", "60"], tmp_path),
        (["/bin/ctest", "--test-dir", str(tmp_path), "--timeout", "12"], tmp_path),
    ]
    codes = iter([0, 1])
    build = cpp.Build(tmp_path / "out", True, ())
    assert mutation.rebuilt(build, tmp_path) is True and mutation.rebuilt(build, tmp_path) is False
    assert calls[-1] == (["/bin/cmake", "--build", str(tmp_path / "out")], tmp_path)


def test_a_mutant_is_written_judged_and_taken_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "native").mkdir()
    target = tmp_path / "native/a.cpp"
    target.write_text("int a = 1;\n", encoding="utf-8")
    mutant = Mutant("native/a.cpp", 1, "1 を 2 に変えた", "int a = 2;\n")
    build = cpp.Build(tmp_path / "out", True, ())
    seen = list[tuple[str, object]]()
    builds, passes = iter([True, True, False]), iter([True, False])

    def rebuilt(found: cpp.Build, home: Path) -> bool:
        seen.append((target.read_text(encoding="utf-8"), (found, home)))
        return next(builds)

    def tests_pass(directory: Path, limit: int) -> tuple[bool, float]:
        seen.append((target.read_text(encoding="utf-8"), (directory, limit)))
        return next(passes), 1.0

    monkeypatch.setattr(mutation, "rebuilt", rebuilt)
    monkeypatch.setattr(mutation, "tests_pass", tests_pass)
    assert mutation.verdict(tmp_path, "native", build, mutant, 17) == mutation.ALIVE
    assert target.read_text(encoding="utf-8") == "int a = 1;\n"
    assert seen == [("int a = 2;\n", (build, tmp_path / "native")), ("int a = 2;\n", (tmp_path / "out", 17))]
    assert mutation.verdict(tmp_path, "native", build, mutant, 17) == mutation.KILLED
    assert mutation.verdict(tmp_path, "native", build, mutant, 17) == mutation.UNBUILT
    assert len(seen) == 5 and target.read_text(encoding="utf-8") == "int a = 1;\n"


def test_a_project_is_examined_only_when_it_holds_mutants_and_its_tests_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "native").mkdir()
    one = Mutant("native/a.cpp", 1, "x", "")
    two = Mutant("native/b.cpp", 2, "y", "")
    far = Mutant("other/c.cpp", 3, "z", "")
    state = {"built": True, "sound": True, "seconds": 7.4}
    assembled, limits, judged_with = list[Path](), list[int](), list[tuple[str, int]]()
    outcomes = {"native/a.cpp": mutation.ALIVE, "native/b.cpp": mutation.UNBUILT}

    def assemble(source: Path) -> cpp.Build:
        assembled.append(source)
        return cpp.Build(tmp_path / "out", state["built"] is True, ())

    def tests_pass(_directory: Path, limit: int) -> tuple[bool, float]:
        limits.append(limit)
        return state["sound"] is True, float(state["seconds"])

    def verdict(_directory: Path, _home: str, _build: cpp.Build, mutant: Mutant, limit: int) -> str:
        judged_with.append((mutant.path, limit))
        return outcomes[mutant.path]

    monkeypatch.setattr(cpp, "assemble", assemble)
    monkeypatch.setattr(mutation, "tests_pass", tests_pass)
    monkeypatch.setattr(mutation, "verdict", verdict)
    assert mutation.survivors(tmp_path, "native", [one, two, far]) == ([], [])
    assert assembled == []
    (tmp_path / "native" / cpp.PROJECT).write_text("", encoding="utf-8")
    assert mutation.survivors(tmp_path, "native", [far]) == ([], []) and assembled == []
    assert mutation.survivors(tmp_path, "native", [one, two, far]) == ([], [one])
    assert assembled == [tmp_path / "native"] and limits == [60]
    assert judged_with == [("native/a.cpp", 27), ("native/b.cpp", 27)]
    outcomes.update({"native/a.cpp": mutation.KILLED, "native/b.cpp": mutation.KILLED})
    state["seconds"] = 0.2
    assert mutation.survivors(tmp_path, "native", [one, two]) == ([one, two], [])
    assert judged_with[-1] == ("native/b.cpp", 10)
    state["seconds"] = 2.0
    assert mutation.survivors(tmp_path, "native", [one]) == ([one], []) and judged_with[-1] == ("native/a.cpp", 11)
    state["sound"] = False
    assert mutation.survivors(tmp_path, "native", [one]) is None and len(judged_with) == 5
    state.update({"sound": True, "built": False})
    before = len(limits)
    assert mutation.survivors(tmp_path, "native", [one]) is None and len(limits) == before


def test_a_tree_that_cannot_be_read_passes_with_zero(native: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    native.write(SOURCE, scenarios.BOUNDED_SOURCE)
    asked = list[str | None]()

    @contextmanager
    def unreadable(_root: Path, after: str | None) -> Generator[Path | None]:
        asked.append(after)
        yield None

    monkeypatch.setattr(mutation, "scratch", unreadable)
    assert mutation.run(context(native, SOURCE)) == Result(mutation.NAME, True, 0)
    assert mutation.run(context(native, SOURCE, after="head")) == Result(mutation.NAME, True, 0)
    assert mutation.run(context(native, SOURCE, after="index")).ok is True and asked == [None, "HEAD", None]
