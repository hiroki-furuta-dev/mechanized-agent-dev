import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from mechanized_agent_dev import cpp, tools
from mechanized_agent_dev.model import Context, Result

FORMAT_NAME = "clang-format"
LINT_NAME = "clang-tidy"
BUILD_NAME = "cpp-build"
TESTS_NAME = "ctest"
FORMAT_FIX = "直し方: uv run mad format を実行する(書式だけを直す。意味は変えない)"
LINT_FIX = (
    "直し方: 上の指摘を1件ずつ直す。抑止の記法(NOLINT)はコメントの検査が止める。"
    "直したら、もう一度 uv run mad check を実行する"
)
BUILD_FIX = (
    "直し方: 上のエラーと警告を1件ずつ直す。警告はエラーとして扱う(-Wall -Wextra -Wpedantic、MSVC は /W4)。"
    "警告を消す指定(-Wno-…、#pragma)は足さない"
)
OUTSIDE_FIX = (
    "直し方: そのソースを CMakeLists.txt の add_library か add_executable に足す。"
    "要らないソースなら消す。ビルドに入っていないソースは、コンパイルも lint もされない"
)
TESTS_FIX = "直し方: 上の失敗を直してから、もう一度 uv run mad check を実行する"
NOTHING_LINTED = "clang-tidy にかけたソースが0件だった。直し方: cpp-build の指摘を先に直す"
NOT_BUILT = "ビルドが通っていないので、テストを実行できなかった(cpp-build の指摘を先に直す)"
NO_TESTS = (
    "合格したテストが0件だった。直し方: CMakeLists.txt に enable_testing() と add_test() を書き、"
    "少なくとも1件が実行されて合格するようにする。無効にしたテストと skip は合格に数えない"
)


def style_args() -> tuple[str, ...]:
    return (f"--style=file:{cpp.setting('clang-format.yaml')}",)


def run_format(context: Context) -> Result:
    files = tools.owned(context, *cpp.PATTERNS)
    if not files:
        return Result(FORMAT_NAME, True, 0)
    absent = cpp.missing("clang-format")
    if absent is not None:
        return Result(FORMAT_NAME, False, 0, (absent,))
    code, lines = cpp.run(
        [str(cpp.tool("clang-format")), "--dry-run", "--Werror", *style_args(), "--", *files], context.root
    )
    if code != 0:
        return Result(FORMAT_NAME, False, len(files), (*lines, FORMAT_FIX))
    return Result(FORMAT_NAME, True, len(files))


def prepared(context: Context, name: str) -> tuple[list[cpp.Build], Result | None]:
    absent = cpp.missing("cmake", "ninja")
    if absent is not None:
        return [], Result(name, False, 0, (absent,))
    homes = cpp.projects(context)
    if not homes:
        return [], Result(name, False, 0, (cpp.NO_PROJECT,))
    return [cpp.build(context, home) for home in homes], None


def units(context: Context) -> tuple[str, ...]:
    return tuple(name for name in tools.owned(context, *cpp.PATTERNS) if Path(name).suffix in cpp.SOURCES)


def run_build(context: Context) -> Result:
    if not tools.owned(context, *cpp.PATTERNS):
        return Result(BUILD_NAME, True, 0)
    builds, stopped = prepared(context, BUILD_NAME)
    if stopped is not None:
        return stopped
    failed = tuple(line for found in builds if not found.ok for line in found.lines)
    if failed:
        return Result(BUILD_NAME, False, 0, (*failed, BUILD_FIX))
    known = frozenset(path for found in builds for path in cpp.compiled(found.directory))
    wanted = units(context)
    outside = tuple(name for name in wanted if (context.root / name).resolve() not in known)
    if outside:
        messages = tuple(f"{name}: ビルドに入っていない" for name in outside)
        return Result(BUILD_NAME, False, len(wanted) - len(outside), (*messages, OUTSIDE_FIX))
    return Result(BUILD_NAME, True, len(wanted))


def run_lint(context: Context) -> Result:
    if not tools.owned(context, *cpp.PATTERNS):
        return Result(LINT_NAME, True, 0)
    absent = cpp.missing("clang-tidy")
    if absent is not None:
        return Result(LINT_NAME, False, 0, (absent,))
    builds, stopped = prepared(context, LINT_NAME)
    if stopped is not None:
        return stopped
    count, messages = 0, list[str]()
    for found in builds:
        known = cpp.compiled(found.directory)
        files = [name for name in units(context) if (context.root / name).resolve() in known]
        if not found.ok or not files:
            continue
        code, lines = cpp.run(
            [
                str(cpp.tool("clang-tidy")),
                "-p",
                str(found.directory),
                f"--config-file={cpp.setting('clang-tidy.yaml')}",
                "--quiet",
                *files,
            ],
            context.root,
        )
        count += len(files)
        messages.extend(lines if code != 0 else ())
    if messages:
        return Result(LINT_NAME, False, count, (*messages, LINT_FIX))
    if count == 0:
        return Result(LINT_NAME, False, 0, (NOTHING_LINTED,))
    return Result(LINT_NAME, True, count)


def passed_count(report: Path) -> int | None:
    try:
        tree = ElementTree.parse(report)
    except (FileNotFoundError, ElementTree.ParseError):
        return None
    total = 0
    for suite in tree.iter("testsuite"):
        total += int(suite.get("tests", "0"))
        total -= sum(int(suite.get(key, "0")) for key in ("failures", "errors", "skipped", "disabled"))
    return total


def run_tests(context: Context) -> Result:
    absent = cpp.missing("ctest")
    if absent is not None:
        return Result(TESTS_NAME, False, 0, (absent,))
    builds, stopped = prepared(context, TESTS_NAME)
    if stopped is not None:
        return stopped
    passed, messages = 0, list[str]()
    for found in builds:
        if not found.ok:
            messages.append(NOT_BUILT)
            continue
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "junit.xml"
            code, lines = cpp.run(
                [str(cpp.tool("ctest")), "--test-dir", str(found.directory), "--output-junit", str(report)],
                context.root,
            )
            counted = passed_count(report)
        passed += counted or 0
        messages.extend(lines if code != 0 or counted is None else ())
    if messages:
        return Result(TESTS_NAME, False, passed, (*messages, TESTS_FIX))
    if passed == 0:
        return Result(TESTS_NAME, False, 0, (NO_TESTS,))
    return Result(TESTS_NAME, True, passed)
