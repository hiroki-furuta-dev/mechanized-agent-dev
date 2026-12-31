import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from lab import csharp as scenarios
from lab import repo as lab
from mechanized_agent_dev import checks, csharp
from mechanized_agent_dev.checks import csharp_mutation as mutation
from mechanized_agent_dev.checks.cpp_mutation import ALIVE, KILLED, UNBUILT, unsound
from mechanized_agent_dev.checks.mutation_tally import ENTRUSTED_FIX, Mutant
from mechanized_agent_dev.model import Config, Context, Remote, Result

SOLUTION = "core/Demo.sln"
OTHER = "core2/Other.sln"
SOURCE = "core/Scale/Scaler.cs"
TEST = "core/Scale.Tests/ScalerTests.cs"
SPLIT_SOURCE = scenarios.SOURCE.replace(
    scenarios.BODY,
    scenarios.BODY + "\n    public static int Bounded(int value)\n    {\n        if (value > 100)\n        {\n"
    "            return 100;\n        }\n        return value + 0;\n    }\n",
)
SPLIT_NOTE = "変え方の候補 5 件: 試した 3、試していない 2(同じ行のほかの変異 2)"
REFUSED_NOTE = "変え方の候補 5 件: 試した 2、試していない 3(同じ行のほかの変異 2、変えるとビルドできない 1)"
UNBUILDABLE_NOTE = (
    "変え方の候補 5 件: 試した 0、試していない 5(同じ行のほかの変異 2、変える前のコードをビルドできない 3)"
)
PLACES = [f"{SOURCE}:{line} 100 を 101 に変えた" for line in (9, 11)]
NAMING = scenarios.SOURCE.replace(
    scenarios.BODY,
    scenarios.BODY + "\n    public static int Rank(int value)\n    {\n        switch (value)\n        {\n"
    "            case 1:\n                return 7;\n            case 2:\n                return 8;\n"
    "            default:\n                return value;\n        }\n    }\n",
)
NAMING_TEST = scenarios.HALF_TEST.replace(
    "    public void HalfRoundsDown() => Assert.Equal(4, Scaler.Half(9));\n",
    "    public void RankIsPinned()\n    {\n        Assert.Equal(7, Scaler.Rank(1));\n"
    "        Assert.Equal(8, Scaler.Rank(2));\n        Assert.Equal(3, Scaler.Rank(3));\n    }\n",
)


@pytest.fixture
def sharp(bare: lab.Repo) -> lab.Repo:
    for relative, text in scenarios.FILES.items():
        bare.write(relative, text)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "sharp")
    return bare


@pytest.fixture(autouse=True)
def forgotten() -> Generator[None]:
    csharp.built.clear()
    yield
    csharp.built.clear()


def context(repo: lab.Repo, *changed: str, after: str = "worktree") -> Context:
    settings = Config(None, (), languages=(("core/", "csharp"),))
    return Context(repo.path, settings, changed, False, frozenset(), after=after, language="csharp")


def judged(repo: lab.Repo, files: dict[str, str], after: str = "worktree") -> Result:
    for relative, text in files.items():
        repo.write(relative, text)
    return mutation.run(context(repo, *files, after=after))


def changes(source: str, lines: frozenset[int] | None = None) -> list[tuple[int, str, str]]:
    return [(found.line, found.what, found.source) for found in mutation.mutants("a.cs", source, lines)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("bool F(int a) => a == 1;\n", ["== を != に変えた", "1 を 2 に変えた"]),
        ("bool F() => a <= b && c >= d;\n", ["<= を > に変えた", "&& を || に変えた", ">= を < に変えた"]),
        ("int F() => a + b - c * d;\n", ["+ を - に変えた", "- を + に変えた", "* を + に変えた"]),
        ("bool F() => a is null;\n", ["is を is not に変えた"]),
        (
            "bool F() => a is not null || true;\n",
            ["is not を is に変えた", "|| を && に変えた", "true を false に変えた"],
        ),
        ("var isnt = this.list;\n", []),
        ("Dictionary<string, List<int>> F(int? a) => a ?? b;\n", []),
        ("#if A == 1\n#region 2\n", []),
        ('var s = "a == 1" + @"c:\\ ""2""" + $"{a} 3"; // d != 4\n/* e < 5 */\n', ["+ を - に変えた"] * 2),
        ('var r = """5 == "6" """;\nvar c = \'7\';\n', []),
        ("var x = 1.5 + 0x10 + 1_000 + 2e3 + 7u + 1e-3 + 4E+5 + .5;\n", ["+ を - に変えた"] * 7),
        ("var y = a3[1..3];\n", ["1 を 2 に変えた", "3 を 4 に変えた"]),
        ("var z = 9.ToString();\n", ["9 を 10 に変えた"]),
        ("x <<= 1; y = p>>2;\n", ["1 を 2 に変えた", "2 を 3 に変えた"]),
    ],
)
def test_operators_patterns_and_whole_numbers_in_code_are_changed(source: str, expected: list[str]) -> None:
    assert [what for _line, what, _text in changes(source)] == expected


def test_each_mutant_changes_one_place_and_knows_its_line() -> None:
    source = 'int F(int a)\n{\n    var s = "a\\"==";\n    return a is not 1 ? 2 : 3;\n}\n'
    assert changes(source) == [
        (4, "is not を is に変えた", source.replace("is not 1", "is 1")),
        (4, "1 を 2 に変えた", source.replace("not 1 ?", "not 2 ?")),
        (4, "2 を 3 に変えた", source.replace("? 2 :", "? 3 :")),
        (4, "3 を 4 に変えた", source.replace(": 3;", ": 4;")),
    ]
    assert changes(source, frozenset({1, 2, 3, 5})) == [] and len(changes(source, frozenset({4}))) == 4
    assert changes("var a = b is 1;\n")[0][2] == "var a = b is not 1;\n"


def test_masking_keeps_every_place() -> None:
    source = 'int a = 12; // x\nvar s = @"q\n1";\n'
    assert mutation.masked(source) == "int a = 12;     \nvar s =    \n  ;\n"


def test_sources_are_the_files_that_are_not_tests_and_can_be_read(tmp_path: Path) -> None:
    assert mutation.is_source(SOURCE) and not mutation.is_source(TEST) and not mutation.is_source(SOLUTION)
    (tmp_path / "a.cs").write_text("int a;\n", encoding="utf-8")
    (tmp_path / "b.cs").write_bytes(b"\xff\xfe")
    assert [mutation.read(tmp_path / name) for name in ("a.cs", "b.cs", "c.cs")] == ["int a;\n", None, None]
    assert mutation.home(SOLUTION) == "core" and mutation.home("Demo.sln") == "."


def test_a_run_is_stopped_at_its_time_limit(tmp_path: Path) -> None:
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        csharp.run([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, tmp_path, 1)
    assert time.monotonic() - started < 30.0
    assert csharp.run([sys.executable, "-c", "print(1)"], tmp_path, tmp_path) == (0, ("1",))


def test_the_tests_and_the_build_are_run_with_their_arguments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = list[tuple[list[str], Path, Path, float | None]]()
    answers = iter([0, 1, None, 0, 1])
    clock = iter([100.0, 107.5, 200.0, 200.25, 300.0, 330.0])

    def run(arguments: list[str], cwd: Path, artifacts: Path, timeout: float | None = None) -> tuple[int, list[str]]:
        calls.append((arguments, cwd, artifacts, timeout))
        code = next(answers)
        if code is None:
            raise subprocess.TimeoutExpired(arguments, 30)
        return code, []

    def tick() -> float:
        return next(clock)

    def tool() -> str:
        return "/bin/dotnet"

    monkeypatch.setattr(csharp, "run", run)
    monkeypatch.setattr(csharp, "tool", tool)
    monkeypatch.setattr(time, "monotonic", tick)
    build = csharp.Build(tmp_path / "out", True, ())
    assert mutation.tests_pass(tmp_path, SOLUTION, build, 40) == (True, 7.5)
    assert mutation.tests_pass(tmp_path, SOLUTION, build, 40) == (False, 0.25)
    assert mutation.tests_pass(tmp_path, SOLUTION, build, 40) == (False, 30.0)
    assert calls == [(["/bin/dotnet", "test", SOLUTION, "--no-build"], tmp_path, tmp_path / "out", 40)] * 3
    assert mutation.rebuilt(tmp_path, SOLUTION, build) is True and mutation.rebuilt(tmp_path, SOLUTION, build) is False
    assert calls[-1] == (
        ["/bin/dotnet", "build", SOLUTION, "--no-restore", *csharp.LENIENT],
        tmp_path,
        tmp_path / "out",
        None,
    )
    assert "-warnaserror" not in csharp.LENIENT and "-p:RunAnalyzers=false" in csharp.LENIENT


def test_a_mutant_is_written_tried_nearest_first_and_taken_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "core").mkdir()
    target = tmp_path / "core/a.cs"
    target.write_text("int a = 1;\n", encoding="utf-8")
    mutant = Mutant("core/a.cs", 1, "1 を 2 に変えた", "int a = 2;\n")
    build = csharp.Build(tmp_path / "out", True, ())
    trials = [mutation.Trial(OTHER, build, 31), mutation.Trial(SOLUTION, build, 32)]
    seen = list[tuple[str, str, int]]()
    broken, failing = set[str](), set[str]()

    def rebuilt(directory: Path, name: str, _build: csharp.Build) -> bool:
        assert directory == tmp_path
        seen.append((target.read_text(encoding="utf-8"), name, 0))
        return name not in broken

    def tests_pass(directory: Path, name: str, _build: csharp.Build, limit: int) -> tuple[bool, float]:
        assert directory == tmp_path
        seen.append((target.read_text(encoding="utf-8"), name, limit))
        return name not in failing, 1.0

    monkeypatch.setattr(mutation, "rebuilt", rebuilt)
    monkeypatch.setattr(mutation, "tests_pass", tests_pass)
    text = "int a = 2;\n"
    assert mutation.verdict(tmp_path, trials, mutant) == ALIVE
    assert seen == [(text, SOLUTION, 0), (text, SOLUTION, 32), (text, OTHER, 0), (text, OTHER, 31)]
    assert target.read_text(encoding="utf-8") == "int a = 1;\n"
    failing.add(OTHER)
    assert mutation.verdict(tmp_path, trials, mutant) == KILLED
    seen.clear()
    failing.add(SOLUTION)
    assert mutation.verdict(tmp_path, trials, mutant) == KILLED and len(seen) == 2
    broken.add(SOLUTION)
    assert mutation.verdict(tmp_path, trials, mutant) == UNBUILT and len(seen) == 3
    assert target.read_text(encoding="utf-8") == "int a = 1;\n"


def test_each_target_must_build_and_pass_before_anything_is_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spent = {SOLUTION: 7.4, OTHER: 0.2}
    unbuilt, failing = set[str](), set[str]()
    limits, options = list[int](), list[tuple[str, ...]]()

    def assemble(root: Path, target: str, given: tuple[str, ...]) -> csharp.Build:
        options.append(given)
        return csharp.Build(root / target, target not in unbuilt, ())

    def tests_pass(_directory: Path, target: str, _build: csharp.Build, limit: int) -> tuple[bool, float]:
        limits.append(limit)
        return target not in failing, spent[target]

    monkeypatch.setattr(csharp, "assemble", assemble)
    monkeypatch.setattr(mutation, "tests_pass", tests_pass)
    assert mutation.prepared(tmp_path, [SOLUTION, OTHER]) == [
        mutation.Trial(SOLUTION, csharp.Build(tmp_path / SOLUTION, True, ()), 32),
        mutation.Trial(OTHER, csharp.Build(tmp_path / OTHER, True, ()), 30),
    ]
    assert limits == [900, 900] and options == [csharp.LENIENT] * 2
    failing.add(OTHER)
    assert mutation.prepared(tmp_path, [SOLUTION, OTHER]) is None
    unbuilt.add(SOLUTION)
    assert mutation.prepared(tmp_path, [SOLUTION]) is None and len(limits) == 4


def faked(
    monkeypatch: pytest.MonkeyPatch, verdicts: dict[str, str], strict: bool = True, sound: bool = True
) -> list[str]:
    asked = list[str]()

    def present() -> str:
        return "/bin/dotnet"

    def build(found: Context, _target: str) -> csharp.Build:
        return csharp.Build(found.root, strict, ())

    def prepared(_directory: Path, targets: list[str]) -> list[mutation.Trial] | None:
        asked.extend(targets)
        return [mutation.Trial(target, csharp.Build(Path(), True, ()), 30) for target in targets] if sound else None

    def verdict(_directory: Path, _trials: list[mutation.Trial], mutant: Mutant) -> str:
        return verdicts.get(mutant.what, KILLED)

    monkeypatch.setattr(csharp, "tool", present)
    monkeypatch.setattr(csharp, "build", build)
    monkeypatch.setattr(mutation, "prepared", prepared)
    monkeypatch.setattr(mutation, "verdict", verdict)
    return asked


def test_places_that_live_fail_and_places_that_do_not_build_are_not_counted(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {SOURCE: SPLIT_SOURCE}
    asked = faked(monkeypatch, {"0 を 1 に変えた": UNBUILT})
    assert judged(sharp, files) == Result("csharp-mutation", True, 2, (REFUSED_NOTE,))
    assert asked == [SOLUTION]
    faked(monkeypatch, {"100 を 101 に変えた": ALIVE})
    messages = [f"コードを変えてもテストが落ちない: {place}" for place in PLACES]
    expected = Result("csharp-mutation", False, 3, (*messages, SPLIT_NOTE, mutation.FIX))
    assert judged(sharp, files) == expected
    sharp.must("git", "add", "-A")
    assert judged(sharp, files, after="index") == expected
    sharp.must("git", "commit", "-q", "--no-verify", "-m", "bounded")
    assert judged(sharp, files) == Result("csharp-mutation", True, 0)


def test_an_entrusted_file_passes_only_while_no_local_test_catches_a_change(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    sharp.write(SOURCE, SPLIT_SOURCE)
    given = context(sharp, SOURCE)
    remote = Remote("engine", ("core/",), "engine.json", (SOURCE,))
    entrusting = replace(given, config=replace(given.config, remote=(remote,)))
    counts = f"別の機械(engine)に任せると宣言したファイル {SOURCE}: 変え方の候補 5 件、試した "
    faked(monkeypatch, {"0 を 1 に変えた": UNBUILT, "100 を 101 に変えた": ALIVE})
    assert mutation.run(entrusting) == Result(
        "csharp-mutation",
        True,
        2,
        (
            f"{counts}2 件、生き残り 2 件。別の機械(engine)に任せた: {PLACES[0]}、{PLACES[1]}"
            "(値を変えると気づくかは確かめていない)",
            REFUSED_NOTE,
        ),
    )
    faked(monkeypatch, {"100 を 101 に変えた": ALIVE})
    assert mutation.run(entrusting) == Result(
        "csharp-mutation",
        False,
        3,
        (
            *(f"コードを変えてもテストが落ちない: {place}" for place in PLACES),
            f"{counts}3 件、生き残り 2 件。手元のテストが 1 件を落とした(手元で確かめられる)ので、任せずに不合格にする",
            SPLIT_NOTE,
            ENTRUSTED_FIX,
        ),
    )
    faked(monkeypatch, {}, strict=False)
    assert mutation.run(entrusting) == Result(
        "csharp-mutation", True, 0, (f"{counts}0 件、生き残り 0 件", UNBUILDABLE_NOTE)
    )


def test_the_committed_text_is_read_for_a_commit(sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    base = sharp.head()
    sharp.write(SOURCE, SPLIT_SOURCE)
    sharp.must("git", "commit", "-q", "--no-verify", "-a", "-m", "bounded")
    sharp.write(SOURCE, scenarios.SOURCE)
    faked(monkeypatch, {})
    settings = Config(None, (), languages=(("core/", "csharp"),))
    found = Context(
        sharp.path, settings, (SOURCE,), False, frozenset(), before_ref=base, after="head", language="csharp"
    )
    assert mutation.run(found) == Result("csharp-mutation", True, 3, (SPLIT_NOTE,))


def test_a_copy_whose_tests_do_not_pass_fails_and_says_why(sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {SOURCE: SPLIT_SOURCE}
    faked(monkeypatch, {}, sound=False)
    assert judged(sharp, files) == Result("csharp-mutation", False, 0, (unsound("dotnet-test"),))


def test_changes_that_cannot_be_examined_pass_with_zero(sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    nothing = Result("csharp-mutation", True, 0)
    files = {SOURCE: SPLIT_SOURCE}
    asked = faked(monkeypatch, {}, strict=False)
    assert judged(sharp, files) == Result("csharp-mutation", True, 0, (UNBUILDABLE_NOTE,))
    faked(monkeypatch, {})
    assert judged(sharp, {TEST: scenarios.BOUNDED_TEST}) == nothing
    assert judged(sharp, {SOURCE: scenarios.NAMED_SOURCE}) == nothing
    assert mutation.run(context(sharp, "other/A.cs")) == nothing
    asks = list[str | None]()

    @contextmanager
    def unreadable(_root: Path, after: str | None) -> Generator[Path | None]:
        asks.append(after)
        yield None

    with monkeypatch.context() as patch:
        patch.setattr(mutation, "scratch", unreadable)
        assert [judged(sharp, files, after) for after in ("worktree", "index", "head")] == [nothing] * 3
        assert asks == [None, None, "HEAD"]

    def nowhere() -> str | None:
        return None

    with monkeypatch.context() as patch:
        patch.setattr(csharp, "tool", nowhere)
        assert judged(sharp, files) == nothing
    for path in (SOLUTION, "core/Scale/Scale.csproj", "core/Scale.Tests/Scale.Tests.csproj"):
        (sharp.path / path).unlink()
    assert judged(sharp, files) == Result("csharp-mutation", True, 0, (UNBUILDABLE_NOTE,)) and asked == []


def test_a_place_the_compiler_refuses_is_not_counted_by_the_real_tool(sharp: lab.Repo) -> None:
    assert judged(sharp, {SOURCE: NAMING, TEST: NAMING_TEST}) == Result(
        "csharp-mutation", True, 3, ("変え方の候補 4 件: 試した 3、試していない 1(変えるとビルドできない 1)",)
    )


def test_places_over_the_limit_are_counted(sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    more = "".join(f"\n    public static int More{index}() => {index};\n" for index in range(22))
    faked(monkeypatch, {"0 を 1 に変えた": ALIVE})
    found = judged(sharp, {SOURCE: scenarios.SOURCE.replace(scenarios.BODY, scenarios.BODY + more)})
    assert (found.ok, found.count) == (False, 20) and found.messages[1:] == (
        "変え方の候補 22 件: 試した 20、試していない 2(1回に試す数の上限を超えた 2)",
        mutation.FIX,
    )


def test_the_csharp_kit_has_every_kind_of_check() -> None:
    assert checks.CSHARP.checks()["csharp-mutation"] is mutation.run
    assert [slot.kind for slot in checks.CSHARP.slots if slot.absent] == [] and mutation.LIMIT == 20
