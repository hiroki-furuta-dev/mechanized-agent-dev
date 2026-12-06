import ast
from dataclasses import dataclass
from pathlib import PurePosixPath

from mechanized_agent_dev import gitio
from mechanized_agent_dev.model import Context, Result

NAME = "test-strength"
SKIPS = frozenset({"skip", "skipif", "xfail", "importorskip"})
RAISES = frozenset({"raises", "warns"})
FIX = (
    "直し方: テストの期待値を変えるのはよい。テストを消す・skip にする・assert を減らす変更は、"
    "代わりになるテストと assert を同じ変更で足す。要らなくなった機能のテストを消すなら、作業を止めて、消したい理由を報告に書く"
)


@dataclass(frozen=True)
class Strength:
    tests: int = 0
    asserts: int = 0
    skips: int = 0

    def plus(self, other: "Strength") -> "Strength":
        return Strength(self.tests + other.tests, self.asserts + other.asserts, self.skips + other.skips)


def is_test_file(path: str) -> bool:
    parts = PurePosixPath(path)
    if parts.suffix != ".py":
        return False
    return "tests" in parts.parts[:-1] or parts.name.startswith("test_") or parts.name.endswith("_test.py")


def attribute(node: ast.AST) -> str | None:
    target = node.func if isinstance(node, ast.Call) else node
    return target.attr if isinstance(target, ast.Attribute) else None


def measure(source: str | None) -> Strength:
    if source is None:
        return Strength()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return Strength()
    tests = asserts = skips = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_"):
            tests += 1
        if isinstance(node, ast.Assert):
            asserts += 1
        if isinstance(node, ast.With | ast.AsyncWith):
            asserts += sum(1 for item in node.items if attribute(item.context_expr) in RAISES)
        if isinstance(node, ast.Attribute) and node.attr in SKIPS:
            skips += 1
    return Strength(tests, asserts, skips)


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
    for path in paths:
        before = before.plus(measure(gitio.show(context.root, f"{context.before_ref}:{path}")))
        after = after.plus(measure(after_source(context, path)))
    found = tuple(
        message
        for weaker, message in (
            (after.tests < before.tests, f"テストの関数が減った: {before.tests} → {after.tests}"),
            (after.asserts < before.asserts, f"assert が減った: {before.asserts} → {after.asserts}"),
            (after.skips > before.skips, f"skip・xfail が増えた: {before.skips} → {after.skips}"),
        )
        if weaker
    )
    if not found:
        return Result(NAME, True, len(paths))
    if context.allow_protected:
        return Result(NAME, True, len(paths), tuple(f"テストを弱める変更を通した: {message}" for message in found))
    return Result(NAME, False, len(paths), (*found, FIX))
