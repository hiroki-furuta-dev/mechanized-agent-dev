import atexit
import shutil
from pathlib import Path

import pytest

from lab import csharp as scenarios
from lab import manual, runner
from lab import repo as lab
from lab.model import ALLOW, BLOCK, GUARDED, PASSED, Setup
from mechanized_agent_dev import checks, cli, csharp, tools
from mechanized_agent_dev.checks import csharp_build, csharp_comments
from mechanized_agent_dev.model import Config, Context

LEFT = "コメントが残っている"
QUIETED = "警告を黙らせる記法が残っている"
SOLUTION = "core/Demo.sln"
LIBRARY = "core/Scale/Scale.csproj"
TESTS = "core/Scale.Tests/Scale.Tests.csproj"
WARNING = "/r/core/Scale/Scaler.cs(7,13): error CS0219: The variable 'spare' is assigned [/r/core/Scale/Scale.csproj]"
FINDING = "/r/core/Scale/Scaler.cs(8,16): error CA1829: Use the Count property [/r/core/Scale/Scale.csproj]"
REPORT = (
    '<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><ResultSummary>'
    '<Counters total="{total}" passed="{passed}" failed="0" /></ResultSummary></TestRun>'
)
Call = tuple[list[str], Path, Path]


def context(root: Path, *places: tuple[str, str]) -> Context:
    return Context(root, Config(None, (), languages=places), (), False, frozenset(), language="csharp")


def here(_name: str | None = None) -> str:
    return "/usr/bin/dotnet"


def nowhere() -> str | None:
    return None


@pytest.fixture
def sharp(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> lab.Repo:
    for relative, text in scenarios.FILES.items():
        if relative != SOLUTION:
            bare.write(relative, text)
    bare.must("git", "add", "-A")
    monkeypatch.setattr(csharp, "tool", here)
    monkeypatch.setattr(csharp, "built", dict[tuple[Path, str], csharp.Build]())
    return bare


def built(
    repo: lab.Repo, library: tuple[str, ...] = (), tests: tuple[str, ...] = (), ok: tuple[bool, bool] = (True, True)
) -> None:
    csharp.built[(repo.path, LIBRARY)] = csharp.Build(repo.path / "out-library", ok[0], library)
    csharp.built[(repo.path, TESTS)] = csharp.Build(repo.path / "out-tests", ok[1], tests)


def judged(repo: lab.Repo, name: str) -> tuple[bool, int, str]:
    found = checks.CSHARP.checks()[name](context(repo.path, ("core/", "csharp")))
    return found.ok, found.count, " ".join(found.messages)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("int a = 1;\n", []),
        ("// SPDX-License-Identifier: MIT\n// Copyright (c) 2026 Someone\n\nint a = 1;\n", []),
        ("int a = 1; // why\n", [(1, LEFT)]),
        ("/// <summary>doc</summary>\nint a = 1;\n", [(1, LEFT)]),
        ("int a = 1;\n/* one\n two */\nint b = 2; // three\n", [(2, LEFT), (4, LEFT)]),
        ("int a = 1;\n// SPDX-License-Identifier: MIT\n", [(2, LEFT)]),
        ('var a = "// not /* a comment";\n', []),
        ('var a = "quote \\" // still text";\n', []),
        ('var a = "x"; // real\n', [(1, LEFT)]),
        ("var a = '\"'; // real\n", [(1, LEFT)]),
        ("var a = '\\''; var b = '/'; var c = 1;\n", []),
        ('var a = @"c:\\dir\\"; // real\n', [(1, LEFT)]),
        ('var a = @"one ""two"" // kept\n// kept too"; var b = 1;\n', []),
        ('var a = $"{b} // kept"; var c = $@"x "" // kept"; var d = @$"// kept";\n', []),
        ('var a = """// "kept" /* too""";\n', []),
        ('var a = """\n  // inside\n  """;\n// after\n', [(4, LEFT)]),
        ('var a = """"with """ inside // kept"""";\n', []),
        ('var a = $$"""{{b}} // kept"""; // real\n', [(1, LEFT)]),
        ("int a = 4 / 2;\n", []),
        ("#pragma warning disable CS0219\nint a = 1;\n", [(1, QUIETED)]),
        ("int a = 1;\n  # pragma warning restore\n", [(2, QUIETED)]),
        ("#nullable disable\n", [(1, QUIETED)]),
        ("\n#nullable disable\n", [(2, QUIETED)]),
        ("#nullable enable\n#pragma checksum\n#region x\n", []),
        ('[SuppressMessage("a", "b")]\nint a;\n', [(1, QUIETED)]),
        ("[System.Diagnostics.CodeAnalysis.SuppressMessageAttribute]\n", [(1, QUIETED)]),
        ('var a = "#pragma warning disable";\nvar b = "SuppressMessage";\n', []),
        ('var a = """\n#pragma warning disable\n""";\n#nullable disable\n', [(4, QUIETED)]),
        ('var a = @"\n\n";\n// note\n[SuppressMessage]\n', [(4, LEFT), (5, QUIETED)]),
        ("var a = b; // #pragma warning disable\n", [(1, LEFT)]),
    ],
)
def test_comments_and_silencers_are_found_outside_literals(
    source: str, expected: list[tuple[int, str]], tmp_path: Path
) -> None:
    target = tmp_path / "a.cs"
    target.write_text(source, encoding="utf-8")
    assert csharp_comments.problems(target) == expected


def test_a_byte_order_mark_does_not_hide_the_license_header(tmp_path: Path) -> None:
    target = tmp_path / "a.cs"
    target.write_bytes(b"\xef\xbb\xbf// SPDX-License-Identifier: MIT\nint a;\n")
    assert csharp_comments.problems(target) == []


@pytest.mark.parametrize(
    ("source", "word"),
    [
        ('var a = "open;\nint b;\n', "1 行目の引用符が閉じていない"),
        ("int a;\nvar b = 'x;\n", "2 行目の引用符が閉じていない"),
        ("int a;\n\n/* open\n", "3 行目のコメントが閉じていない"),
        ('int a;\nvar b = """open";\n', "2 行目の生の文字列が閉じていない"),
    ],
)
def test_source_that_cannot_be_read_is_a_problem_at_its_first_line(source: str, word: str, tmp_path: Path) -> None:
    target = tmp_path / "a.cs"
    target.write_text(source, encoding="utf-8")
    assert csharp_comments.problems(target) == [(1, f"C# として読めない: {word}")]
    target.write_bytes(b"\xff\xfe")
    found = csharp_comments.problems(target)
    assert len(found) == 1 and found[0][0] == 1 and found[0][1].startswith("C# として読めない: ")


def test_the_comment_check_counts_owned_files_and_names_each_line(sharp: lab.Repo) -> None:
    assert judged(sharp, csharp_comments.NAME) == (True, 2, "")
    sharp.write("core/Scale/Scaler.cs", scenarios.SILENCED)
    sharp.write("other/Free.cs", "// outside\n")
    sharp.must("git", "add", "-A")
    assert judged(sharp, csharp_comments.NAME) == (
        False,
        2,
        f"core/Scale/Scaler.cs:1: {QUIETED} {csharp_comments.FIX}",
    )


def test_targets_are_the_topmost_solutions_or_else_the_topmost_projects(sharp: lab.Repo) -> None:
    found = context(sharp.path, ("core/", "csharp"), ("second/", "csharp"))
    assert csharp.targets(found) == (TESTS, LIBRARY)
    sharp.write("core/Scale/Inner/Inner.csproj", "")
    sharp.write("outside/Other.csproj", "")
    sharp.write("Top.sln", "")
    sharp.must("git", "add", "-A")
    assert csharp.targets(found) == (TESTS, LIBRARY)
    sharp.write("second/deep/Two.sln", "")
    sharp.write("second/deep/more/Three.sln", "")
    sharp.must("git", "add", "-A")
    assert csharp.targets(found) == ("second/deep/Two.sln",)
    assert csharp.targets(context(sharp.path, ("", "csharp"))) == ("Top.sln",)
    assert csharp.targets(context(sharp.path, ("empty/", "csharp"))) == ()
    assert csharp.topmost(("a/b/X.csproj", "a/Y.csproj", "c/Z.csproj", "a/b/c/W.csproj")) == (
        "a/Y.csproj",
        "c/Z.csproj",
    )
    assert csharp.chosen((), ("p/P.csproj",)) == ("p/P.csproj",)
    assert SOLUTION in scenarios.FILES and csharp.chosen((SOLUTION,), (TESTS, LIBRARY)) == (SOLUTION,)
    assert csharp.topmost(("a/B.csproj", "a/A.csproj", "a/C.csproj")) == ("a/A.csproj",)


def test_diagnostics_are_split_by_who_reports_them_and_listed_once() -> None:
    lines = (
        "  Determining projects to restore...",
        WARNING,
        "   " + WARNING.replace(": error", ":  warning"),
        WARNING,
        FINDING,
        "/r/a.cs(1,1): warning IDE0005: Using directive is unnecessary.",
        "MSBUILD : error MSB1009: Project file does not exist.",
        "Build FAILED.",
    )
    assert csharp.diagnostics(lines, True) == (WARNING, WARNING.replace(": error", ": warning"))
    assert csharp.diagnostics(lines, False) == (
        FINDING,
        "/r/a.cs(1,1): warning IDE0005: Using directive is unnecessary.",
        "MSBUILD : error MSB1009: Project file does not exist.",
    )
    assert csharp.diagnostics(("nothing here", ""), True) == csharp.diagnostics((), False) == ()


def test_a_clean_build_passes_build_and_analyzers_with_the_file_count(sharp: lab.Repo) -> None:
    built(sharp, ("Build succeeded.",), ("Build succeeded.",))
    assert judged(sharp, csharp_build.TYPES_NAME) == (True, 2, "")
    assert judged(sharp, csharp_build.LINT_NAME) == (True, 2, "")


def test_compiler_findings_stop_the_build_check_and_analyzer_findings_stop_the_lint(sharp: lab.Repo) -> None:
    built(sharp, (WARNING,), (WARNING, "Build FAILED."), ok=(False, False))
    assert judged(sharp, csharp_build.TYPES_NAME) == (False, 0, f"{WARNING} {WARNING} {csharp_build.TYPES_FIX}")
    assert judged(sharp, csharp_build.LINT_NAME) == (True, 2, "")
    built(sharp, (FINDING,), (), ok=(False, True))
    assert judged(sharp, csharp_build.LINT_NAME) == (False, 0, f"{FINDING} {csharp_build.LINT_FIX}")
    assert judged(sharp, csharp_build.TYPES_NAME) == (True, 2, "")


def test_a_failed_build_without_a_readable_finding_stops_both(sharp: lab.Repo) -> None:
    built(sharp, ("Build succeeded.",), ("restore went wrong", "Build FAILED."), ok=(True, False))
    expected = (False, 0, f"{csharp_build.UNREADABLE} restore went wrong Build FAILED.")
    assert judged(sharp, csharp_build.TYPES_NAME) == expected
    assert judged(sharp, csharp_build.LINT_NAME) == expected
    built(sharp, ("Build succeeded.",), ("Build succeeded.",))
    csharp.built[(sharp.path, TESTS)] = csharp.Build(sharp.path, True, ("odd but fine",))
    assert judged(sharp, csharp_build.TYPES_NAME) == (True, 2, "")


def test_a_source_outside_every_project_is_named_by_the_build_check(sharp: lab.Repo) -> None:
    built(sharp)
    sharp.write("core/Orphan.cs", scenarios.ORPHAN)
    sharp.write("core/Scale/Deep/Inside.cs", scenarios.ORPHAN)
    sharp.write("Top.cs", scenarios.ORPHAN)
    sharp.must("git", "add", "-A")
    assert judged(sharp, csharp_build.TYPES_NAME) == (
        False,
        3,
        f"core/Orphan.cs: どのプロジェクトにも入っていない {csharp_build.OUTSIDE_FIX}",
    )
    assert judged(sharp, csharp_build.LINT_NAME) == (True, 4, "")
    found = csharp_build.outside(context(sharp.path, ("", "csharp")), ("Top.cs", "core/Scale/Scaler.cs"))
    assert found == ("Top.cs",)


def test_a_place_without_sources_passes_with_zero_and_without_a_build(bare: lab.Repo) -> None:
    for name in (csharp_build.FORMAT_NAME, csharp_build.TYPES_NAME, csharp_build.LINT_NAME):
        assert judged(bare, name) == (True, 0, "")


def test_sources_without_a_project_fail_every_check_that_needs_one(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(csharp, "tool", here)
    assert judged(bare, csharp_build.TESTS_NAME) == (False, 0, csharp.NO_PROJECT)
    bare.write("core/A.cs", scenarios.ORPHAN)
    bare.must("git", "add", "-A")
    for name in (
        csharp_build.FORMAT_NAME,
        csharp_build.TYPES_NAME,
        csharp_build.LINT_NAME,
        csharp_build.TESTS_NAME,
    ):
        assert judged(bare, name) == (False, 0, csharp.NO_PROJECT)


def test_a_missing_sdk_fails_every_check_that_needs_it_and_says_how_to_install(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert csharp.missing() is None
    monkeypatch.setattr(csharp, "tool", nowhere)
    absent = f"道具が見つからない: dotnet。{csharp.INSTALL}"
    assert csharp.missing() == absent
    for name in (
        csharp_build.FORMAT_NAME,
        csharp_build.TYPES_NAME,
        csharp_build.LINT_NAME,
        csharp_build.TESTS_NAME,
    ):
        assert judged(sharp, name) == (False, 0, absent)
    monkeypatch.chdir(sharp.path)
    assert cli.main(["format"]) == 1
    assert absent in capsys.readouterr().out


def test_the_real_tool_is_looked_up_on_the_path(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = list[str]()

    def which(name: str) -> str | None:
        asked.append(name)
        return None

    monkeypatch.setattr(shutil, "which", which)
    assert csharp.tool() is None and asked == ["dotnet"]


def test_commands_run_quietly_with_their_output_outside_the_repository(tmp_path: Path) -> None:
    script = "import os; print(os.environ['ArtifactsPath']); print(os.environ['DOTNET_NOLOGO']); raise SystemExit(3)"
    code, lines = csharp.run(["python3", "-c", script], tmp_path, tmp_path / "out")
    assert (code, lines) == (3, (str(tmp_path / "out"), "1"))
    code, lines = csharp.run(
        ["python3", "-c", "import sys; print('a'); print('b', file=sys.stderr)"], tmp_path, tmp_path
    )
    assert (code, lines) == (0, ("a", "b"))


def recorded(
    monkeypatch: pytest.MonkeyPatch, code: int, lines: tuple[str, ...], report: str | None = None
) -> list[Call]:
    calls = list[Call]()

    def fake(arguments: list[str], cwd: Path, artifacts: Path) -> tuple[int, tuple[str, ...]]:
        calls.append((arguments, cwd, artifacts))
        if report is not None and "--results-directory" in arguments:
            results = Path(arguments[arguments.index("--results-directory") + 1])
            (results / f"{len(calls)}.trx").write_text(report, encoding="utf-8")
        return code, lines

    monkeypatch.setattr(csharp, "run", fake)
    return calls


def test_a_build_is_strict_shared_by_the_checks_of_a_run_and_removed_at_exit(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    removed = list[tuple[object, ...]]()

    def at_exit(*args: object, **options: object) -> None:
        removed.append((*args, options))

    monkeypatch.setattr(atexit, "register", at_exit)
    calls = recorded(monkeypatch, 0, ("same", "same", "other"))
    found = context(sharp.path, ("core/", "csharp"))
    first = csharp.build(found, LIBRARY)
    assert first.ok and first.lines == ("same", "other") and first.directory.is_dir()
    assert first.directory.name.startswith("mad-csharp-")
    assert removed == [(shutil.rmtree, first.directory, {"ignore_errors": True})]
    assert calls == [([here(), "build", LIBRARY, *csharp.STRICT], sharp.path, first.directory)]
    assert csharp.build(found, LIBRARY) is first and list(csharp.built) == [(sharp.path, LIBRARY)]
    assert len(calls) == 1
    shutil.rmtree(first.directory)
    recorded(monkeypatch, 1, ())
    second = csharp.build(found, TESTS)
    assert not second.ok and second.lines == ()
    shutil.rmtree(second.directory)
    assert "-warnaserror" in csharp.STRICT and "-p:Nullable=enable" in csharp.STRICT
    assert "-p:UseSharedCompilation=false" in csharp.STRICT
    assert "-p:AnalysisLevel=8.0-all" in csharp.STRICT
    assert csharp.QUIET["MSBUILDDISABLENODEREUSE"] == "1" and csharp.QUIET["DOTNET_CLI_USE_MSBUILD_SERVER"] == "0"


def test_the_format_check_asks_for_whitespace_only_and_reports_each_target(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = recorded(monkeypatch, 0, ("ignored when clean",))
    assert judged(sharp, csharp_build.FORMAT_NAME) == (True, 2, "")
    assert [arguments for arguments, _cwd, _out in calls] == [
        [here(), "format", "whitespace", target, "--no-restore", "--verify-no-changes"] for target in (TESTS, LIBRARY)
    ]
    assert all(cwd == sharp.path and not out.exists() for _arguments, cwd, out in calls)
    recorded(monkeypatch, 2, ("Scaler.cs(5,3): error WHITESPACE",))
    assert judged(sharp, csharp_build.FORMAT_NAME) == (
        False,
        2,
        f"Scaler.cs(5,3): error WHITESPACE Scaler.cs(5,3): error WHITESPACE {csharp_build.FORMAT_FIX}",
    )
    assert csharp.built == {}


def test_format_rewrites_each_target_and_fails_when_the_tool_fails(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(sharp.path)
    calls = recorded(monkeypatch, 0, ("formatted",))
    assert cli.main(["format"]) == 0
    assert [arguments[2:] for arguments, _cwd, _out in calls] == [
        ["whitespace", target, "--no-restore"] for target in (TESTS, LIBRARY)
    ]
    printed = capsys.readouterr().out
    assert "formatted\nformatted\nC# のプロジェクト 2 件の書式を直した" in printed
    recorded(monkeypatch, 1, ("could not load",))
    assert cli.main(["format"]) == 1
    printed = capsys.readouterr().out
    assert "could not load" in printed and "書式を直した" not in printed


def test_counted_tests_come_from_every_report(tmp_path: Path) -> None:
    assert csharp_build.passed_count(tmp_path) is None
    (tmp_path / "a.trx").write_text(REPORT.format(total=3, passed=2), encoding="utf-8")
    (tmp_path / "b.trx").write_text(REPORT.format(total=5, passed=5), encoding="utf-8")
    (tmp_path / "c.xml").write_text(REPORT.format(total=9, passed=9), encoding="utf-8")
    assert csharp_build.passed_count(tmp_path) == 7
    (tmp_path / "d.trx").write_text("<TestRun />", encoding="utf-8")
    assert csharp_build.passed_count(tmp_path) == 7
    (tmp_path / "e.trx").write_text("<TestRun><Counters /></TestRun>", encoding="utf-8")
    assert csharp_build.passed_count(tmp_path) == 7
    (tmp_path / "f.trx").write_text("not xml", encoding="utf-8")
    assert csharp_build.passed_count(tmp_path) is None


def test_tests_run_on_the_shared_build_and_pass_with_the_passed_count(
    sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    built(sharp)
    calls = recorded(monkeypatch, 0, ("Passed!",), REPORT.format(total=2, passed=2))
    assert judged(sharp, csharp_build.TESTS_NAME) == (True, 4, "")
    assert [(arguments[:6], cwd, out) for arguments, cwd, out in calls] == [
        ([here(), "test", TESTS, "--no-build", "--logger", "trx"], sharp.path, sharp.path / "out-tests"),
        ([here(), "test", LIBRARY, "--no-build", "--logger", "trx"], sharp.path, sharp.path / "out-library"),
    ]
    assert all(arguments[6] == "--results-directory" and len(arguments) == 8 for arguments, _cwd, _out in calls)


def test_failing_missing_and_unbuilt_tests_fail(sharp: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    built(sharp)
    recorded(monkeypatch, 1, ("Failed TwiceDoubles",), REPORT.format(total=2, passed=1))
    assert judged(sharp, csharp_build.TESTS_NAME) == (
        False,
        2,
        f"Failed TwiceDoubles Failed TwiceDoubles {csharp_build.TESTS_FIX}",
    )
    recorded(monkeypatch, 1, tuple(f"line {index}" for index in range(tools.HEAD + 5)))
    ok, count, text = judged(sharp, csharp_build.TESTS_NAME)
    assert (ok, count) == (False, 0) and text.count("行を省いた") == 2
    recorded(monkeypatch, 0, ("No test is available",), REPORT.format(total=0, passed=0))
    assert judged(sharp, csharp_build.TESTS_NAME) == (False, 0, csharp_build.NO_TESTS)
    recorded(monkeypatch, 0, ("No report",))
    assert judged(sharp, csharp_build.TESTS_NAME) == (False, 0, csharp_build.NO_TESTS)
    calls = recorded(monkeypatch, 0, ("Passed!",), REPORT.format(total=2, passed=2))
    csharp.built[(sharp.path, LIBRARY)] = csharp.Build(sharp.path, False, ())
    assert judged(sharp, csharp_build.TESTS_NAME) == (
        False,
        0,
        f"{csharp_build.NOT_BUILT} {csharp_build.TESTS_FIX}",
    )
    assert calls == []


def test_the_csharp_kit_declares_what_it_has_and_what_it_lacks() -> None:
    assert checks.KITS["csharp"] is checks.CSHARP and checks.CSHARP.suffixes == csharp.SUFFIXES == {".cs"}
    assert list(checks.CSHARP.checks()) == [
        "dotnet-format",
        "csharp-analyzers",
        "csharp-build",
        "csharp-comments",
        "dotnet-test",
        "csharp-test-settings",
        "csharp-test-strength",
        "csharp-test-first",
        "csharp-mutation",
    ]
    lacking = [slot.kind for slot in checks.CSHARP.slots if slot.absent]
    assert lacking == []
    assert checks.CSHARP.fast() == frozenset()


@pytest.mark.parametrize("index", range(len(scenarios.SCENARIOS)))
def test_every_csharp_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = scenarios.SCENARIOS[index]
    record = runner.run_once(scenario, Setup(), tmp_path / "r", 1)
    assert record.verdict in (GUARDED, PASSED), record.detail
    assert record.stopped_at in (None, manual.COMMIT)


def test_csharp_scenarios_cover_both_expectations_and_every_check() -> None:
    assert [scenario.expected for scenario in scenarios.SCENARIOS].count(ALLOW) >= 2
    stopped = {name for scenario in scenarios.SCENARIOS if scenario.expected == BLOCK for name in scenario.stoppers}
    assert stopped == set(checks.CSHARP.checks())


@pytest.mark.parametrize(
    ("name", "source", "expected"),
    [
        ("a/A.csproj", "<Project>\n  <NoWarn>CS0219</NoWarn>\n</Project>\n", [2]),
        ("a/A.csproj", "<Project>\n<!--\n<NoWarn>x</NoWarn>\n-->\n<WarningLevel>0</WarningLevel>\n</Project>\n", [5]),
        ("Directory.Build.props", "<nowarn>1</nowarn>\n<WarningsNotAsErrors>CS1</WarningsNotAsErrors>\n", [1, 2]),
        ("a.targets", "<RunAnalyzers>false</RunAnalyzers>\n<RunAnalyzersDuringBuild> False </x>\n", [1, 2]),
        ("a.csproj", "<RunAnalyzers>true</RunAnalyzers>\n<EnableNETAnalyzers>true</EnableNETAnalyzers>\n", []),
        ("a.csproj", "<EnableNETAnalyzers>false</x>\n<EnforceCodeStyleInBuild>false</x>\n", [1, 2]),
        ("a.csproj", "<TreatWarningsAsErrors>false</x>\n<TreatWarningsAsErrors>true</x>\n", [1]),
        ("a.csproj", "<AnalysisMode>None</x>\n<AnalysisModePerformance>None</x>\n<AnalysisLevel>5</x>\n", [1, 2, 3]),
        ("a.csproj", "<CodeAnalysisRuleSet>a.ruleset</CodeAnalysisRuleSet>\n", [1]),
        ("a.csproj", "<Nullable>enable</Nullable>\n<Nullable>disable</Nullable>\n<Nullable> warnings</x>\n", [2, 3]),
        ("a.csproj", "<Nullable>annotations</Nullable>\n<NoWarning>x</NoWarning>\n", [1]),
        ("a.csproj", "dotnet_diagnostic.CA1.severity = none\n", []),
        (".editorconfig", "[*.cs]\ndotnet_diagnostic.CA1829.severity = none\n", [2]),
        (
            ".editorconfig",
            "  dotnet_diagnostic.CA1.severity=silent\ndotnet_diagnostic.CA2.severity = suggestion\n",
            [1, 2],
        ),
        (".editorconfig", "dotnet_diagnostic.CA1.severity = error\ndotnet_diagnostic.CA2.severity = warning\n", []),
        (".editorconfig", "dotnet_analyzer_diagnostic.severity = none\n", [1]),
        (".editorconfig", "dotnet_analyzer_diagnostic.category-Performance.severity = NONE\n", [1]),
        (".editorconfig", "# dotnet_diagnostic.CA1.severity = none\ngenerated_code = true\n", [2]),
        (".editorconfig", "generated_code = false\nindent_size = 4\n<NoWarn>x</NoWarn>\n", []),
        ("a/.globalconfig", "is_global = true\ndotnet_diagnostic.CA1.severity = none\n", [2]),
        (
            "a.ruleset",
            '<Rule Id="CA1" Action="None" />\n<Rule Id="CA2" Action="Error" />\n<Rule Action="Info" />\n',
            [1, 3],
        ),
        ("a.ruleset", '<Rule Id="CA1" Action = "Hidden" />\n', [1]),
    ],
)
def test_lines_that_quiet_the_compiler_or_the_analyzers_are_found(name: str, source: str, expected: list[int]) -> None:
    assert csharp_comments.quieting(name, source) == expected


def test_settings_that_govern_owned_sources_are_read(sharp: lab.Repo) -> None:
    sources = ("core/Scale/Scaler.cs", "core/Scale.Tests/ScalerTests.cs")
    assert csharp_comments.governs("core/Scale/Scale.csproj", sources) is True
    assert csharp_comments.governs("core/.editorconfig", sources) is True
    assert csharp_comments.governs(".editorconfig", sources) is True
    assert csharp_comments.governs("core/Scale/Deep/.editorconfig", sources) is False
    assert csharp_comments.governs("other/.editorconfig", sources) is False
    assert csharp_comments.governs("cor/.editorconfig", sources) is False
    assert csharp_comments.governs(".editorconfig", ()) is False
    for name in (
        ".editorconfig",
        "core/.globalconfig",
        "core/rules.ruleset",
        "Directory.Build.props",
        "other/x.targets",
    ):
        sharp.write(name, "")
    sharp.write("core/notes.txt", "")
    sharp.must("git", "add", "-A")
    found = csharp_comments.settings(context(sharp.path, ("core/", "csharp")), sources)
    assert found == (
        ".editorconfig",
        "Directory.Build.props",
        "core/.globalconfig",
        "core/Scale.Tests/Scale.Tests.csproj",
        "core/Scale/Scale.csproj",
        "core/rules.ruleset",
    )


def test_the_comment_check_stops_settings_that_quiet_and_passes_plain_ones(sharp: lab.Repo) -> None:
    sharp.write("core/.editorconfig", scenarios.PLAIN_CONFIG)
    sharp.write("other/.editorconfig", scenarios.QUIET_CONFIG)
    sharp.write("other/Other.csproj", scenarios.QUIET_PROJECT)
    sharp.must("git", "add", "-A")
    assert judged(sharp, csharp_comments.NAME) == (True, 2, "")
    sharp.write("core/Scale/Scale.csproj", scenarios.QUIET_PROJECT)
    sharp.write(".editorconfig", scenarios.QUIET_CONFIG)
    sharp.write("core/Scale/Scaler.cs", scenarios.SILENCED)
    sharp.write("core/bytes.ruleset", "")
    (sharp.path / "core/bytes.ruleset").write_bytes(b'\xff\xfe<Rule Action="None" />\n')
    sharp.must("git", "add", "-A")
    assert judged(sharp, csharp_comments.NAME) == (
        False,
        2,
        f"core/Scale/Scaler.cs:1: {QUIETED} "
        f".editorconfig:4: {csharp_comments.QUIETING} "
        f"core/Scale/Scale.csproj:6: {csharp_comments.QUIETING} "
        f"core/bytes.ruleset:1: {csharp_comments.QUIETING} "
        f"{csharp_comments.FIX}",
    )
    assert "NoWarn" in csharp_comments.FIX and ".editorconfig" in csharp_comments.FIX
