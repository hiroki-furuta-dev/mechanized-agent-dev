import ast
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from mechanized_agent_dev import gitio, tools
from mechanized_agent_dev.model import Context, Result

NAME = "test-strength"
SKIPS = frozenset({"skip", "skipif", "xfail", "importorskip"})
RAISES = frozenset({"raises", "warns"})
SKIP_MODULES = frozenset({"pytest", "unittest"})
SWALLOWERS = frozenset({"AssertionError", "Exception", "BaseException"})
FIX = (
    "直し方: テストの期待値を変えるのはよい。テストを消す・skip にする・assert を減らす変更と、"
    "値を確かめる assert を、None でないことや真偽だけを見る assert に換える変更は、"
    "代わりになるテストと assert を同じ変更で足す。要らなくなった機能のテストを消すなら、作業を止めて、消したい理由を報告に書く"
)


@dataclass(frozen=True)
class Strength:
    tests: int = 0
    asserts: int = 0
    skips: int = 0
    exact: int = 0

    def plus(self, other: "Strength") -> "Strength":
        return Strength(
            self.tests + other.tests,
            self.asserts + other.asserts,
            self.skips + other.skips,
            self.exact + other.exact,
        )


def is_test_file(path: str) -> bool:
    parts = PurePosixPath(path)
    if parts.suffix != ".py":
        return False
    return "tests" in parts.parts[:-1] or parts.name.startswith("test_") or parts.name.endswith("_test.py")


def attribute(node: ast.AST) -> str | None:
    target = node.func if isinstance(node, ast.Call) else node
    return target.attr if isinstance(target, ast.Attribute) else None


def root_name(node: ast.AST) -> str | None:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def skip_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    holders, direct = set[str](), set[str]()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            holders.update(alias.asname or alias.name for alias in node.names if alias.name in SKIP_MODULES)
        if isinstance(node, ast.ImportFrom) and node.module in SKIP_MODULES:
            for alias in node.names:
                (direct if alias.name in SKIPS else holders).add(alias.asname or alias.name)
    return holders, direct


def swallowed(tree: ast.Module) -> set[int]:
    hidden = set[int]()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        caught = [name for handler in node.handlers for name in handler_names(handler)]
        if any(name in SWALLOWERS for name in caught):
            hidden.update(id(inner) for statement in node.body for inner in ast.walk(statement))
    return hidden


def handler_names(handler: ast.ExceptHandler) -> list[str]:
    kind = handler.type
    if kind is None:
        return ["BaseException"]
    kinds = kind.elts if isinstance(kind, ast.Tuple) else [kind]
    return [node.id for node in kinds if isinstance(node, ast.Name)]


def weights(tree: ast.Module, instances: Mapping[str, int] | None) -> dict[int, int]:
    found = dict[int, int]()
    if instances is None:
        return found
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_"):
            found.update({id(inner): instances.get(node.name, 0) for inner in ast.walk(node)})
    return found


def checks_a_value(test: ast.expr) -> bool:
    if isinstance(test, ast.BoolOp):
        parts = [checks_a_value(value) for value in test.values]
        return any(parts) if isinstance(test.op, ast.And) else all(parts)
    if isinstance(test, ast.Compare):
        return not all(isinstance(operator, ast.NotEq | ast.IsNot) for operator in test.ops)
    return False


def measure(source: str | None, instances: Mapping[str, int] | None = None) -> Strength:
    if source is None:
        return Strength()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return Strength()
    holders, direct = skip_names(tree)
    hidden = swallowed(tree)
    weight = weights(tree, instances)
    tests = asserts = skips = exact = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_"):
            tests += 1
        if isinstance(node, ast.Assert) and not isinstance(node.test, ast.Constant) and id(node) not in hidden:
            asserts += weight.get(id(node), 1)
            exact += weight.get(id(node), 1) if checks_a_value(node.test) else 0
        if isinstance(node, ast.With | ast.AsyncWith) and id(node) not in hidden:
            raised = sum(1 for item in node.items if attribute(item.context_expr) in RAISES)
            asserts += raised * weight.get(id(node), 1)
            exact += raised * weight.get(id(node), 1)
        if isinstance(node, ast.Attribute) and node.attr in SKIPS and root_name(node) in holders:
            skips += 1
        if isinstance(node, ast.Name) and node.id in direct and isinstance(node.ctx, ast.Load):
            skips += 1
    return Strength(tests, asserts, skips, exact)


def collected(context: Context) -> tuple[set[str], set[str]] | None:
    with tools.extracted(context.root, context.before_ref) as directory:
        before = None if directory is None else tools.collect(directory, own_source=True)
    after = tools.collect(context.root, own_source=False)
    return None if before is None or after is None else (before, after)


def instances(nodes: set[str], path: str) -> Counter[str]:
    return Counter(node.rsplit("::", 1)[-1].split("[", 1)[0] for node in nodes if node.startswith(f"{path}::"))


def after_source(context: Context, path: str) -> str | None:
    if context.after == "index":
        return gitio.show(context.root, f":{path}")
    if context.after == "head":
        return gitio.show(context.root, f"HEAD:{path}")
    target = context.root / path
    return target.read_text(encoding="utf-8") if target.is_file() else None


def run(context: Context) -> Result:
    paths = tuple(path for path in context.changed if is_test_file(path))
    before = after = Strength()
    nodes = collected(context) if paths else None
    for path in paths:
        then = None if nodes is None else instances(nodes[0], path)
        now = None if nodes is None else instances(nodes[1], path)
        before = before.plus(measure(gitio.show(context.root, f"{context.before_ref}:{path}"), then))
        after = after.plus(measure(after_source(context, path), now))
    had, has = (before.tests, after.tests) if nodes is None else (len(nodes[0]), len(nodes[1]))
    found = tuple(
        message
        for weaker, message in (
            (has < had, f"収集されるテストが減った: {had} → {has}"),
            (after.asserts < before.asserts, f"assert が減った: {before.asserts} → {after.asserts}"),
            (after.skips > before.skips, f"skip・xfail が増えた: {before.skips} → {after.skips}"),
            (after.exact < before.exact, f"値を確かめる assert が減った: {before.exact} → {after.exact}"),
        )
        if weaker
    )
    if not found:
        return Result(NAME, True, len(paths))
    if context.allow_protected:
        return Result(NAME, True, len(paths), tuple(f"テストを弱める変更を通した: {message}" for message in found))
    return Result(NAME, False, len(paths), (*found, FIX))
