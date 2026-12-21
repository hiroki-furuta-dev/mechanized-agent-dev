import shutil
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from mechanized_agent_dev import csharp, scope, tools
from mechanized_agent_dev.checks.csharp_test_guards import is_project_file, is_test_file
from mechanized_agent_dev.checks.python_test_first import Step, after_tree, steps
from mechanized_agent_dev.model import Context, Result

NAME = "csharp-test-first"
HEADING = "The following Tests are available:"
RESULT = "{http://microsoft.com/schemas/VisualStudio/TeamTest/2010}UnitTestResult"
PASSED = "Passed"
FIX = (
    "直し方: 新しいテストは、今回の変更が無いと落ちるものにする(変更の前のコードに当てて、落ちることを確かめてある。"
    "ビルドできないことも「落ちる」に数える)。既にある振る舞いのテストを足すだけなら、ソースの変更とは別の commit に分ける"
    "(この検査は commit ごとに見る)"
)


def names(lines: tuple[str, ...]) -> set[str]:
    found, listing = set[str](), False
    for line in lines:
        if line.strip() == HEADING:
            listing = True
        elif listing and line.startswith(" ") and line.strip():
            found.add(line.strip())
        else:
            listing = False
    return found


def listed(root: Path, target: str, build: csharp.Build) -> set[str]:
    code, lines = csharp.run([str(csharp.tool()), "test", target, "--no-build", "--list-tests"], root, build.directory)
    return names(lines) if code == 0 else set()


def outcomes(directory: Path) -> dict[str, str]:
    found = dict[str, str]()
    for report in sorted(directory.glob("*.trx")):
        try:
            tree = ElementTree.parse(report)
        except ElementTree.ParseError:
            continue
        for result in tree.iter(RESULT):
            name, outcome = str(result.get("testName")), str(result.get("outcome"))
            found[name] = outcome if found.get(name, PASSED) == PASSED else found[name]
    return found


def passed_on(root: Path, target: str, build: csharp.Build, wanted: list[str]) -> list[str]:
    with tempfile.TemporaryDirectory() as scratch:
        csharp.run(
            [str(csharp.tool()), "test", target, "--no-build", "--logger", "trx", "--results-directory", scratch],
            root,
            build.directory,
        )
        found = outcomes(Path(scratch))
    return [name for name in wanted if found.get(name) == PASSED]


def carried(after: Path, before: Path, paths: list[str]) -> None:
    for path in paths:
        if (after / path).is_file():
            (before / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(after / path, before / path)


def compare(
    context: Context, step: Step, target: str, before: Path, after: Path, moving: list[str]
) -> tuple[int, list[str], int]:
    now = csharp.build(context, target) if step.after is None else csharp.assemble(after, target)
    if not now.ok:
        return 0, [], 0
    earlier = listed(before, target, csharp.assemble(before, target))
    current = listed(after, target, now)
    added = sorted(current - earlier)
    if not added:
        return len(added), [], len(earlier - current)
    carried(after, before, moving)
    moved = csharp.assemble(before, target)
    return len(added), passed_on(before, target, moved, added) if moved.ok else [], len(earlier - current)


def examine(context: Context, step: Step) -> tuple[int, list[str], int]:
    language = context.language or ""
    owned = scope.owned(context.config, language, step.changed)
    tests = [path for path in owned if is_test_file(path)]
    moving = [*tests, *(path for path in owned if is_project_file(path))]
    sources = any(Path(path).suffix in csharp.SUFFIXES and not is_test_file(path) for path in owned)
    if not tests or not sources or csharp.missing() is not None:
        return 0, [], 0
    total, passed, removed = 0, list[str](), 0
    with tools.extracted(context.root, step.before) as before, after_tree(context.root, step.after) as after:
        if before is None or after is None:
            return 0, [], 0
        for target in csharp.targets(context):
            count, found, gone = compare(context, step, target, before, after, moving)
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
