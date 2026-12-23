import re
import shutil
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from mechanized_agent_dev import cpp, scope, tools
from mechanized_agent_dev.checks.cpp_test_guards import is_project_file, is_test_file
from mechanized_agent_dev.checks.python_test_first import Step, after_tree, steps
from mechanized_agent_dev.model import Context, Result

NAME = "cpp-test-first"
LISTED = re.compile(r"^\s*Test\s+#\d+:\s+(\S+)\s*$", re.MULTILINE)
PASSED = "run"
TROUBLES = ("failure", "error", "skipped")
FIX = (
    "直し方: 新しいテストは、今回の変更が無いと落ちるものにする(変更の前のコードに当てて、落ちることを確かめてある。"
    "ビルドできないことも「落ちる」に数える)。既にある振る舞いのテストを足すだけなら、ソースの変更とは別の commit に分ける"
    "(この検査は commit ごとに見る)"
)


def listed(directory: Path) -> set[str]:
    code, lines = cpp.run([str(cpp.tool("ctest")), "-N", "--test-dir", str(directory)], directory)
    return set(LISTED.findall("\n".join(lines))) if code == 0 else set()


def passed_on(directory: Path, names: list[str]) -> list[str]:
    chosen = "^(" + "|".join(re.escape(name) for name in names) + ")$"
    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "junit.xml"
        cpp.run(
            [str(cpp.tool("ctest")), "--test-dir", str(directory), "-R", chosen, "--output-junit", str(report)],
            directory,
        )
        try:
            tree = ElementTree.parse(report)
        except (FileNotFoundError, ElementTree.ParseError):
            return []
    passed = {
        str(case.get("name"))
        for case in tree.iter("testcase")
        if case.get("status") == PASSED and all(case.find(trouble) is None for trouble in TROUBLES)
    }
    return [name for name in names if name in passed]


def carried(after: Path, before: Path, paths: list[str]) -> None:
    for path in paths:
        if (after / path).is_file():
            (before / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(after / path, before / path)


def compare(
    context: Context, step: Step, home: str, before: Path, after: Path, moving: list[str]
) -> tuple[int, list[str], int]:
    if not (after / home / cpp.PROJECT).is_file():
        return 0, [], 0
    now = cpp.build(context, home) if step.after is None else cpp.assemble(after / home)
    if not now.ok:
        return 0, [], 0
    then = cpp.assemble(before / home) if (before / home / cpp.PROJECT).is_file() else None
    earlier = listed(then.directory) if then is not None and then.ok else set[str]()
    current = listed(now.directory)
    added = sorted(current - earlier)
    if not added:
        return 0, [], 0
    carried(after, before, moving)
    moved = cpp.assemble(before / home)
    return len(added), passed_on(moved.directory, added) if moved.ok else [], len(earlier - current)


def examine(context: Context, step: Step) -> tuple[int, list[str], int]:
    language = context.language or ""
    owned = scope.owned(context.config, language, step.changed)
    tests = [path for path in owned if is_test_file(path)]
    moving = [*tests, *(path for path in owned if is_project_file(path))]
    sources = any(Path(path).suffix in cpp.SUFFIXES and not is_test_file(path) for path in owned)
    if not tests or not sources or cpp.missing("cmake", "ninja", "ctest") is not None:
        return 0, [], 0
    total, passed, removed = 0, list[str](), 0
    with tools.extracted(context.root, step.before) as before, after_tree(context.root, step.after) as after:
        if before is None or after is None:
            return 0, [], 0
        for home in cpp.projects(context):
            count, found, gone = compare(context, step, home, before, after, moving)
            total, removed = total + count, removed + gone
            passed.extend(found)
    return total, passed, removed


def run(context: Context) -> Result:
    total, messages = 0, list[str]()
    for step in steps(context):
        count, passed, removed = examine(context, step)
        total += count
        if len(passed) > removed:
            where = "まだ commit していない変更" if step.after is None else f"commit {step.after[:7]}"
            messages.extend(f"新しいテストが、変更の前のコードでも通る({where}): {name}" for name in passed)
            if removed:
                messages.append(f"(同じ変更で無くなったテストは {removed} 件で、通った新しいテストのほうが多い)")
    if not messages:
        return Result(NAME, True, total)
    return Result(NAME, False, total, (*messages, FIX))
