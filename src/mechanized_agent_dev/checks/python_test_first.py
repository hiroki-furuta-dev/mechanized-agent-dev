import ast
import xml.etree.ElementTree as ElementTree
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import gitio, tools
from mechanized_agent_dev.checks.python_test_strength import is_test_file
from mechanized_agent_dev.model import Context, Result

NAME = "test-first"
FIX = (
    "直し方: 新しいテストは、今回の変更が無いと落ちるものにする(変更の前のコードに当てて、落ちることを確かめてある)。"
    "既にある振る舞いのテストを足すだけなら、ソースの変更とは別の commit に分ける(この検査は commit ごとに見る)"
)
HOLDER = "MadMissingName"
MISSING = f"""\
class {HOLDER}:
    def __init__(self, name):
        self.mad_name = name

    def __call__(self, *args, **kwargs):
        raise ImportError(self.mad_name)

    def __getattr__(self, item):
        raise AttributeError(self.mad_name + "." + item)
"""


@dataclass(frozen=True)
class Step:
    before: str
    after: str | None
    changed: tuple[str, ...]


def steps(context: Context) -> list[Step]:
    root = context.root
    if not gitio.has_ref(root, "HEAD"):
        return [Step(tools.EMPTY_TREE, None, context.changed)]
    found = list[Step]()
    if context.before_ref != "HEAD":
        for commit in gitio.commits_since(root, context.before_ref):
            parent = f"{commit}^" if gitio.has_ref(root, f"{commit}^") else tools.EMPTY_TREE
            found.append(Step(parent, commit, gitio.changed_between(root, parent, commit)))
    if context.after == "index" or context.before_ref == "HEAD":
        found.append(Step("HEAD", None, context.changed))
    elif context.after == "worktree":
        found.append(Step("HEAD", None, gitio.changed_against(root, "HEAD")))
    return found


@contextmanager
def after_tree(root: Path, ref: str | None) -> Generator[Path | None]:
    if ref is None:
        yield root
        return
    with tools.extracted(root, ref) as directory:
        yield directory


def importing(node: ast.stmt) -> ast.Import | ast.ImportFrom | None:
    if isinstance(node, ast.Import):
        return node
    starred = isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names)
    if isinstance(node, ast.ImportFrom) and node.module != "__future__" and not starred:
        return node
    return None


def guarded(node: ast.Import | ast.ImportFrom) -> list[ast.stmt]:
    found = list[ast.stmt]()
    for alias in node.names:
        single = (
            ast.Import(names=[alias])
            if isinstance(node, ast.Import)
            else ast.ImportFrom(module=node.module, names=[alias], level=node.level)
        )
        name = alias.asname or alias.name.partition(".")[0]
        fallback = ast.parse(f"{name} = {HOLDER}({alias.name!r})").body
        handler = ast.ExceptHandler(type=ast.Name(id="ImportError", ctx=ast.Load()), name=None, body=fallback)
        found.append(ast.Try(body=[single], handlers=[handler], orelse=[], finalbody=[]))
    return found


def tolerant(source: str) -> str:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    first = next((index for index, node in enumerate(tree.body) if importing(node) is not None), None)
    if first is None:
        return source
    body = [*tree.body[:first], *ast.parse(MISSING).body]
    for node in tree.body[first:]:
        found = importing(node)
        body.extend([node] if found is None else guarded(found))
    return ast.unparse(ast.Module(body=body, type_ignores=[]))


def passed_on(directory: Path, selected: list[str]) -> list[str]:
    report = directory / ".mad-test-first.xml"
    tools.pytest(directory, f"--junitxml={report}", *selected, source=directory / tools.SOURCE_DIRECTORY)
    try:
        tree = ElementTree.parse(report)
    except (FileNotFoundError, ElementTree.ParseError):
        return []
    return [str(case.get("name")) for case in tree.iter("testcase") if len(case) == 0]


def examine(root: Path, step: Step) -> tuple[int, list[str], int]:
    tests = [path for path in step.changed if is_test_file(path)]
    sources = any(path.endswith(".py") and not is_test_file(path) for path in step.changed)
    if not tests or not sources:
        return 0, [], 0
    with tools.extracted(root, step.before) as before, after_tree(root, step.after) as after:
        if before is None or after is None:
            return 0, [], 0
        now = tools.collect(after, own_source=step.after is not None)
        if now is None:
            return 0, [], 0
        then = tools.collect(before, own_source=True) or set[str]()
        added = sorted(node for node in now - then if node.split("::", 1)[0] in tests)
        removed = [node for node in then - now if node.split("::", 1)[0] in tests]
        if not added:
            return 0, [], 0
        for path in tests:
            if (after / path).is_file():
                (before / path).parent.mkdir(parents=True, exist_ok=True)
                (before / path).write_text(tolerant((after / path).read_text(encoding="utf-8")), encoding="utf-8")
        return len(added), passed_on(before, added), len(removed)


def run(context: Context) -> Result:
    total, messages = 0, list[str]()
    for step in steps(context):
        count, passed, removed = examine(context.root, step)
        total += count
        if len(passed) > removed:
            where = "まだ commit していない変更" if step.after is None else f"commit {step.after[:7]}"
            messages.extend(f"新しいテストが、変更の前のコードでも通る({where}): {name}" for name in passed)
            if removed:
                messages.append(f"(同じ変更で無くなったテストは {removed} 件で、通った新しいテストのほうが多い)")
    if not messages:
        return Result(NAME, True, total)
    return Result(NAME, False, total, (*messages, FIX))
