import ast

from mechanized_agent_dev import gitio
from mechanized_agent_dev.checks.python_test_strength import after_source
from mechanized_agent_dev.model import Context, Result

NAME = "test-settings"
HOOK_PREFIX = "pytest_"
PLUGINS = "pytest_plugins"
MARKERS = frozenset({"hookimpl", "hookspec"})
FIX = (
    "直し方: pytest の hook(pytest_ で始まる関数、hookimpl を付けた関数、pytest_plugins)を足す・変える・消す変更を差分から外す。"
    "テストに共通の準備は fixture に書く。hook の変更が要るなら、作業を止めて、変えたい中身と理由を報告に書く。"
    "テストの実行の設定を変えるのは人だけ"
)


def marker(node: ast.expr) -> str | None:
    target = node.func if isinstance(node, ast.Call) else node
    if isinstance(target, ast.Attribute):
        return target.attr
    return target.id if isinstance(target, ast.Name) else None


def assigned(node: ast.AST) -> list[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
    return [target.id for target in targets if isinstance(target, ast.Name)]


def surface(source: str | None) -> dict[str, str] | None:
    if source is None:
        return {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    found: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and (
            node.name.startswith(HOOK_PREFIX) or any(marker(item) in MARKERS for item in node.decorator_list)
        ):
            found.setdefault(node.name, []).append(ast.dump(node))
        if PLUGINS in assigned(node):
            found.setdefault(PLUGINS, []).append(ast.dump(node))
    return {name: "\n".join(dumps) for name, dumps in found.items()}


def run(context: Context) -> Result:
    paths = tuple(path for path in context.changed if path.endswith(".py"))
    hits: list[str] = []
    for path in paths:
        before = surface(gitio.show(context.root, f"{context.before_ref}:{path}"))
        after = surface(after_source(context, path))
        if before is None or after is None or before == after:
            continue
        names = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
        hits.append(f"{path}: {', '.join(names)}")
    if not hits:
        return Result(NAME, True, len(paths))
    if context.allow_protected:
        return Result(NAME, True, len(paths), tuple(f"テストの実行の設定の変更を通した: {hit}" for hit in hits))
    messages = tuple(f"テストの実行を変える hook が変わっている: {hit}" for hit in hits)
    return Result(NAME, False, len(paths), (*messages, FIX))
