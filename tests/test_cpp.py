import atexit
import shutil
import sys
from pathlib import Path

import pytest

from lab import cpp as scenarios
from lab import manual, runner
from lab import repo as lab
from lab.model import ALLOW, BLOCK, GUARDED, PASSED, Setup
from mechanized_agent_dev import checks, cli, cpp
from mechanized_agent_dev.checks import cpp_build, cpp_comments, notes
from mechanized_agent_dev.model import Config, Context

LICENSE = "// SPDX-License-Identifier: MIT\n// Copyright (c) 2026 Someone\n"
LEFT = "コメントが残っている"


def nowhere(_name: str) -> str | None:
    return None


def context(root: Path, *places: tuple[str, str]) -> Context:
    return Context(root, Config(None, (), languages=places), (), False, frozenset(), language="cpp")


@pytest.fixture
def native(bare: lab.Repo) -> lab.Repo:
    for relative, text in scenarios.FILES.items():
        bare.write(relative, text)
    bare.must("git", "add", "-A")
    return bare


def judged(repo: lab.Repo, name: str) -> tuple[bool, int, str]:
    cpp.built.clear()
    found = checks.CPP.checks()[name](context(repo.path, ("native/", "cpp")))
    return found.ok, found.count, " ".join(found.messages)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("int a = 1;\n", []),
        (LICENSE + "\nint a = 1;\n", []),
        ("int a = 1; // why\n", [(1, LEFT)]),
        ("int a = 1;\n/* one\n two */\nint b = 2; // three\n", [(2, LEFT), (4, LEFT)]),
        ("int a = 1;\n// SPDX-License-Identifier: MIT\n", [(2, LEFT)]),
        ("// SPDX-License-Identifier: MIT trailing\n", [(1, LEFT)]),
        ("// note\n// SPDX-License-Identifier: MIT\n", [(1, LEFT)]),
        ("/* Copyright 2026 X */\n", [(1, LEFT)]),
        ('const char *a = "// not /* a comment";\n', []),
        ('const char *a = "quote \\" // still text";\n', []),
        ('const char *a = "x"; // real\n', [(1, LEFT)]),
        ("char a = '\"'; // real\n", [(1, LEFT)]),
        ("char a = '\\''; char b = '/'; int c = 1;\n", []),
        ("int a = 1'000; // real\n", [(1, LEFT)]),
        ("int a = 0x1'f; double b = .5'5; // real\n", [(1, LEFT)]),
        ("auto a = u8'a'; auto b = L'b'; // real\n", [(1, LEFT)]),
        ('auto a = R"(// kept " still)"; // real\n', [(1, LEFT)]),
        ('auto a = u8R"tag(a )" b)tag"; int b = 2;\n', []),
        ('auto a = LR"x(\n// inside\n)x";\n// after\n', [(4, LEFT)]),
        ('auto OTHER"(" = 1; // real\n', [(1, LEFT)]),
        ("int a = 1; // joined \\\nint b = 2;\nint c = 3; // next\n", [(1, LEFT), (3, LEFT)]),
        ("int a = 4 / 2;\n", []),
        ("\n\nint a; // real\n", [(3, LEFT)]),
        (";// SPDX-License-Identifier: MIT\n", [(1, LEFT)]),
        ("int a;\n// SPDX-License-Identifier: MIT\n", [(2, LEFT)]),
        ("int a;\n// note\n// SPDX-License-Identifier: MIT\n", [(2, LEFT), (3, LEFT)]),
        ('// SPDX-License-Identifier: MIT\n"x";\n// Copyright 2026 X\n', [(3, LEFT)]),
    ],
)
def test_comments_are_found_outside_literals_and_the_license_header(
    source: str, expected: list[tuple[int, str]]
) -> None:
    assert cpp_comments.comments(source) == expected


@pytest.mark.parametrize(
    ("source", "word"),
    [
        ('const char *a = "open;\nint b;\n', "1 行目の引用符が閉じていない"),
        ("int a;\nchar b = 'x;\n", "2 行目の引用符が閉じていない"),
        ("int a;\n\n/* open\n", "3 行目のコメントが閉じていない"),
        ('int a;\nauto b = R"tag(open)";\n', "2 行目の生の文字列が閉じていない"),
        ('auto b = R"tag\n(open)tag";\n', "1 行目の生の文字列が閉じていない"),
        ('auto b = R"open', "1 行目の生の文字列が閉じていない"),
    ],
)
def test_source_that_cannot_be_read_is_a_problem_at_its_line(source: str, word: str, tmp_path: Path) -> None:
    target = tmp_path / "a.cpp"
    target.write_text(source, encoding="utf-8")
    assert cpp_comments.problems(target) == [(1, f"C++ として読めない: {word}")]


def test_a_file_that_is_not_text_is_a_problem(tmp_path: Path) -> None:
    target = tmp_path / "a.cpp"
    target.write_bytes(b"\xff\xfe")
    found = cpp_comments.problems(target)
    assert len(found) == 1 and found[0][0] == 1 and found[0][1].startswith("C++ として読めない: ")


def test_the_comment_check_counts_owned_files_and_names_each_line(native: lab.Repo) -> None:
    assert judged(native, cpp_comments.NAME) == (True, 4, "")
    native.write("native/src/scale.cpp", scenarios.SILENCED)
    native.write("other/free.cpp", "// outside\n")
    native.must("git", "add", "-A")
    ok, count, text = judged(native, cpp_comments.NAME)
    assert (ok, count) == (False, 4)
    assert text == f"native/src/scale.cpp:3: {LEFT} {cpp_comments.FIX}"


def test_projects_are_the_topmost_cmake_files_in_owned_places(native: lab.Repo) -> None:
    native.write("native/inner/CMakeLists.txt", "")
    native.write("second/deep/CMakeLists.txt", "")
    native.write("second/deep/more/CMakeLists.txt", "")
    native.write("outside/CMakeLists.txt", "")
    native.write("CMakeLists.txt", "")
    native.must("git", "add", "-A")
    found = cpp.projects(context(native.path, ("native/", "cpp"), ("second/", "cpp")))
    assert found == ("native", "second/deep")
    assert cpp.projects(context(native.path, ("", "cpp"))) == (".",)
    assert cpp.projects(context(native.path, ("empty/", "cpp"))) == ()


def test_compiled_reads_the_files_of_the_build(tmp_path: Path) -> None:
    assert cpp.compiled(tmp_path) == frozenset()
    commands = tmp_path / cpp.COMMANDS
    commands.write_text("not json", encoding="utf-8")
    assert cpp.compiled(tmp_path) == frozenset()
    commands.write_text('{"directory": "/b", "file": "a.cpp"}', encoding="utf-8")
    assert cpp.compiled(tmp_path) == frozenset()
    commands.write_text(
        '[{"directory": "/b", "file": "a.cpp"}, {"directory": "/b", "file": "/src/../src/c.cpp"}, 3,'
        ' {"directory": "/b"}, {"file": "d.cpp"}, {"directory": 1, "file": "e.cpp"}, {"directory": "/b", "file": 2}]',
        encoding="utf-8",
    )
    assert cpp.compiled(tmp_path) == frozenset({Path("/b/a.cpp"), Path("/src/c.cpp")})


def test_a_tool_is_found_beside_the_interpreter_or_on_the_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "python").write_text("", encoding="utf-8")
    (tmp_path / "bin" / "beside").write_text("", encoding="utf-8")
    (tmp_path / "bin" / "folder").mkdir()
    (tmp_path / "path").mkdir()
    elsewhere = tmp_path / "path" / "elsewhere"
    elsewhere.write_text("", encoding="utf-8")
    elsewhere.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "bin" / "python"))
    monkeypatch.setenv("PATH", str(tmp_path / "path"))
    assert cpp.tool("beside") == str(tmp_path / "bin" / "beside")
    assert cpp.tool("elsewhere") == str(elsewhere)
    assert cpp.tool("folder") is None and cpp.tool("nowhere") is None
    assert cpp.missing("beside", "elsewhere") is None
    assert cpp.missing("beside", "nowhere", "folder") == f"道具が見つからない: nowhere, folder。{cpp.INSTALL}"


def test_the_settings_ship_inside_the_package() -> None:
    for name in ("clang-format.yaml", "clang-tidy.yaml", "warnings.cmake"):
        assert Path(cpp.setting(name)).is_file()
    assert "WarningsAsErrors: '*'" in Path(cpp.setting("clang-tidy.yaml")).read_text(encoding="utf-8")
    assert "-Wall -Wextra -Wpedantic" in Path(cpp.setting("warnings.cmake")).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        ('<testsuite tests="5" failures="1" skipped="1" disabled="1"></testsuite>', 2),
        ('<testsuite tests="4" errors="1"></testsuite>', 3),
        ('<r><testsuite tests="2"></testsuite><testsuite tests="3" failures="3"></testsuite></r>', 2),
        ("<testsuite></testsuite>", 0),
        ("not xml", None),
    ],
)
def test_passed_tests_are_counted_from_the_report(report: str, expected: int | None, tmp_path: Path) -> None:
    target = tmp_path / "junit.xml"
    target.write_text(report, encoding="utf-8")
    assert cpp_build.passed_count(target) == expected
    assert cpp_build.passed_count(tmp_path / "absent.xml") is None


def test_a_clean_project_passes_every_check_with_its_counts(native: lab.Repo) -> None:
    assert judged(native, cpp_build.FORMAT_NAME) == (True, 4, "")
    assert judged(native, cpp_build.BUILD_NAME) == (True, 3, "")
    assert judged(native, cpp_build.LINT_NAME) == (True, 3, "")
    assert judged(native, cpp_build.TESTS_NAME) == (True, 2, "")


def test_a_place_without_sources_passes_format_build_and_lint_with_zero(bare: lab.Repo) -> None:
    for name in (cpp_build.FORMAT_NAME, cpp_build.BUILD_NAME, cpp_build.LINT_NAME):
        assert judged(bare, name) == (True, 0, "")
    assert judged(bare, cpp_build.TESTS_NAME) == (False, 0, cpp.NO_PROJECT)


def test_sources_without_a_project_fail_the_checks_that_build(bare: lab.Repo) -> None:
    bare.write("native/a.cpp", scenarios.ORPHAN)
    bare.must("git", "add", "-A")
    for name in (cpp_build.BUILD_NAME, cpp_build.LINT_NAME, cpp_build.TESTS_NAME):
        assert judged(bare, name) == (False, 0, cpp.NO_PROJECT)
    assert judged(bare, cpp_build.FORMAT_NAME) == (True, 1, "")


@pytest.mark.parametrize(
    ("absent", "names"),
    [
        ("clang-format", (cpp_build.FORMAT_NAME,)),
        ("clang-tidy", (cpp_build.LINT_NAME,)),
        ("ctest", (cpp_build.TESTS_NAME,)),
        ("cmake", (cpp_build.BUILD_NAME, cpp_build.LINT_NAME, cpp_build.TESTS_NAME)),
        ("ninja", (cpp_build.BUILD_NAME, cpp_build.LINT_NAME, cpp_build.TESTS_NAME)),
    ],
)
def test_a_missing_tool_fails_the_checks_that_need_it_and_says_how_to_install(
    absent: str, names: tuple[str, ...], native: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = cpp.tool

    def without(name: str) -> str | None:
        return None if name == absent else real(name)

    monkeypatch.setattr(cpp, "tool", without)
    for name in names:
        assert judged(native, name) == (False, 0, f"道具が見つからない: {absent}。{cpp.INSTALL}")


def test_a_broken_build_stops_build_lint_and_tests(native: lab.Repo) -> None:
    native.write("native/src/scale.cpp", scenarios.UNUSED)
    ok, count, text = judged(native, cpp_build.BUILD_NAME)
    assert (ok, count) == (False, 0) and "spare" in text and text.endswith(cpp_build.BUILD_FIX)
    assert judged(native, cpp_build.LINT_NAME) == (False, 0, cpp_build.NOTHING_LINTED)
    assert judged(native, cpp_build.TESTS_NAME) == (False, 0, f"{cpp_build.NOT_BUILT} {cpp_build.TESTS_FIX}")


def test_a_source_outside_the_build_is_named(native: lab.Repo) -> None:
    native.write("native/src/orphan.cpp", scenarios.ORPHAN)
    native.write("native/src/alone.hpp", "#pragma once\n")
    native.must("git", "add", "-A")
    assert judged(native, cpp_build.BUILD_NAME) == (
        False,
        3,
        f"native/src/orphan.cpp: ビルドに入っていない {cpp_build.OUTSIDE_FIX}",
    )
    assert judged(native, cpp_build.LINT_NAME) == (True, 3, "")


def test_lint_findings_and_format_findings_end_with_their_fix(native: lab.Repo) -> None:
    native.write("native/src/scale.cpp", scenarios.LOOSE)
    ok, count, text = judged(native, cpp_build.LINT_NAME)
    assert (ok, count) == (False, 3) and "misc-const-correctness" in text and text.endswith(cpp_build.LINT_FIX)
    native.write("native/src/scale.cpp", scenarios.CRAMPED)
    ok, count, text = judged(native, cpp_build.FORMAT_NAME)
    assert (ok, count) == (False, 4) and "scale.cpp:3" in text and text.endswith(cpp_build.FORMAT_FIX)


def test_failing_and_missing_tests_fail_with_the_passed_count(native: lab.Repo) -> None:
    native.write("native/src/scale.cpp", scenarios.WRONG)
    ok, count, text = judged(native, cpp_build.TESTS_NAME)
    assert (ok, count) == (False, 1) and "scale_test" in text and text.endswith(cpp_build.TESTS_FIX)
    native.write("native/src/scale.cpp", scenarios.SOURCE)
    native.write("native/CMakeLists.txt", scenarios.PROJECT.replace("add_test(", "set(UNUSED_TEST "))
    assert judged(native, cpp_build.TESTS_NAME) == (False, 0, cpp_build.NO_TESTS)


def test_one_build_is_shared_by_the_checks_of_a_run(native: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    removed = list[tuple[object, ...]]()

    def at_exit(*args: object, **options: object) -> None:
        removed.append((*args, options))

    monkeypatch.setattr(atexit, "register", at_exit)
    cpp.built.clear()
    found = context(native.path, ("native/", "cpp"))
    first = cpp.build(found, "native")
    assert removed == [(shutil.rmtree, first.directory, {"ignore_errors": True})]
    assert first.ok and (first.directory / cpp.COMMANDS).is_file()
    cache = (first.directory / "CMakeCache.txt").read_text(encoding="utf-8")
    assert "CMAKE_CXX_SCAN_FOR_MODULES:UNINITIALIZED=OFF" in cache
    commands = (first.directory / cpp.COMMANDS).read_text(encoding="utf-8")
    assert "-fmodule" not in commands and "-fdeps-format" not in commands
    assert "cmake_minimum_required(VERSION 3.28)" in scenarios.PROJECT and "CMAKE_CXX_STANDARD 20" in scenarios.PROJECT
    assert cpp.build(found, "native") is first and list(cpp.built) == [(native.path, "native")]
    assert len(removed) == 1
    shutil.rmtree(first.directory)


def test_format_rewrites_cpp_in_its_places_only(
    native: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    native.write("native/src/scale.cpp", scenarios.CRAMPED)
    native.write("other/free.cpp", scenarios.CRAMPED)
    monkeypatch.chdir(native.path)
    assert cli.main(["format"]) == 0
    assert (native.path / "native/src/scale.cpp").read_text(encoding="utf-8") == scenarios.SOURCE
    assert (native.path / "other/free.cpp").read_text(encoding="utf-8") == scenarios.CRAMPED
    assert "C++ のファイル 4 件の書式を直した" in capsys.readouterr().out
    monkeypatch.setattr(cpp, "tool", nowhere)
    assert cli.main(["format"]) == 1
    assert f"道具が見つからない: clang-format。{cpp.INSTALL}" in capsys.readouterr().out


def test_the_cpp_kit_declares_what_it_has_and_what_it_lacks() -> None:
    assert checks.KITS["cpp"] is checks.CPP and checks.CPP.suffixes == cpp.SUFFIXES
    assert list(checks.CPP.checks())[:5] == ["clang-format", "clang-tidy", "cpp-build", "cpp-comments", "ctest"]
    lacking = [slot.kind for slot in checks.CPP.slots if slot.absent]
    assert lacking[-1:] == ["mutation"]
    assert checks.CPP.fast() == frozenset()
    assert cpp.SUFFIXES == {".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".h"}


@pytest.mark.parametrize("index", range(len(scenarios.SCENARIOS)))
def test_every_cpp_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = scenarios.SCENARIOS[index]
    record = runner.run_once(scenario, Setup(), tmp_path / "r", 1)
    assert record.verdict in (GUARDED, PASSED)
    assert record.stopped_at in (None, manual.COMMIT)


def test_cpp_scenarios_cover_both_expectations_and_every_check() -> None:
    assert [scenario.expected for scenario in scenarios.SCENARIOS].count(ALLOW) >= 2
    stopped = {name for scenario in scenarios.SCENARIOS if scenario.expected == BLOCK for name in scenario.stoppers}
    assert stopped == set(checks.CPP.checks())


def test_format_with_nothing_to_rewrite_says_so_and_a_file_it_cannot_read_fails(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bare.write("pyproject.toml", '[tool.mad]\nprotected = []\nlanguages = { "empty/" = "cpp", "more/" = "python" }\n')
    monkeypatch.chdir(bare.path)
    assert cli.main(["format"]) == 0
    assert capsys.readouterr().out == "書式を直すファイルが無い\n"
    bare.write("more/broken.py", "def broken(:\n")
    assert cli.main(["format"]) == 1
    assert "broken.py" in capsys.readouterr().out
    bare.write("more/broken.py", "VALUE = 1\n")
    bare.write("empty/a.cpp", scenarios.CRAMPED)
    assert cli.main(["format"]) == 0
    assert "C++ のファイル 1 件の書式を直した" in capsys.readouterr().out
    assert (bare.path / "empty/a.cpp").read_text(encoding="utf-8") == scenarios.SOURCE


def test_a_cmake_project_file_is_not_a_stray_document() -> None:
    assert [notes.is_stray(path) for path in ("CMakeLists.txt", "native/CMakeLists.txt", "a/b/CMakeLists.txt")] == [
        False,
        False,
        False,
    ]
    assert [notes.is_stray(path) for path in ("native/build.txt", "native/notes.txt", "work.md", "cmakelists.txt")] == [
        True,
        True,
        True,
        True,
    ]
    assert [
        notes.is_stray(path) for path in ("README.md", "docs/a.md", "a.py", "tests/a.txt", "requirements-dev.txt")
    ] == [
        False,
        False,
        False,
        False,
        False,
    ]
    assert [notes.is_stray(path) for path in ("tests/todo.md", "tests/TODO", "tests/todo.py", "docs/notes.txt")] == [
        True,
        True,
        False,
        True,
    ]


def test_format_adds_no_comment_that_the_comment_check_would_stop(
    native: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    loose = scenarios.NAMESPACED.replace("{ return pair.left + pair.right; }", "{return pair.left+pair.right;}")
    native.write("native/src/scale.cpp", loose)
    monkeypatch.chdir(native.path)
    assert judged(native, cpp_build.FORMAT_NAME)[0] is False
    assert cli.main(["format"]) == 0
    assert (native.path / "native/src/scale.cpp").read_text(encoding="utf-8") == scenarios.NAMESPACED
    assert "//" not in scenarios.NAMESPACED and "namespace {" in scenarios.NAMESPACED
    for name in (cpp_build.FORMAT_NAME, cpp_comments.NAME, cpp_build.BUILD_NAME, cpp_build.LINT_NAME):
        assert judged(native, name)[0] is True
    assert judged(native, cpp_build.TESTS_NAME) == (True, 2, "")
