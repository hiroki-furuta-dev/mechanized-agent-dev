import ast
import sys
from pathlib import Path

STREAMS = frozenset({"stdout", "stderr"})
FIX = (
    "シナリオの判定が、終了コードだけを見ていて、出力の中身を比べていない。中身が違っても合格になる。"
    "直し方: 出るはずの文が proc.stdout か proc.stderr にあることも、判定の条件に入れる"
)


def reads(node: ast.AST, names: frozenset[str]) -> bool:
    return any(isinstance(part, ast.Attribute) and part.attr in names for part in ast.walk(node))


def judged_by_code(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Outcome"
        and bool(node.args)
        and isinstance(node.args[0], ast.IfExp)
        and reads(node.args[0].test, frozenset({"returncode"}))
    )


def unread(text: str) -> list[int]:
    found = list[int]()
    for function in ast.walk(ast.parse(text)):
        if not isinstance(function, ast.FunctionDef):
            continue
        parts = list(ast.walk(function))
        if not any(isinstance(part, ast.Compare) and reads(part, STREAMS) for part in parts):
            found.extend(part.lineno for part in parts if isinstance(part, ast.Call) and judged_by_code(part))
    return found


def main(paths: list[str]) -> int:
    messages = [
        f"{path}:{line}: {FIX}"
        for path in paths
        if path.endswith(".py")
        for line in unread(Path(path).read_text(encoding="utf-8"))
    ]
    print("\n".join(messages))
    return 1 if messages else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
