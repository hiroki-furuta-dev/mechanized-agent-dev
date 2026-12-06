import ast
import io
import tokenize
from pathlib import Path

from mechanized_agent_dev import tools
from mechanized_agent_dev.model import Context, Result

NAME = "comments"
ALLOWED_PREFIXES = ("# SPDX-License-Identifier:", "# Copyright ")
FIX = (
    "直し方: 残してよいのは shebang とライセンスの表示だけ。作業の指示でコメントを頼まれていても、このリポジトリには残さず、"
    "書くはずだった中身を最後の報告に書く。制約はテスト・型・lint にする。"
    "使い方は引数の説明(--help)とエラー文に書く。採らなかった案と理由は決定の記録に書く。どれでもなければ消す"
)


def allowed(text: str, line: int) -> bool:
    return (line == 1 and text.startswith("#!")) or text.startswith(ALLOWED_PREFIXES)


def comments(source: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT and not allowed(token.string, token.start[0]):
            found.append((token.start[0], "コメントが残っている"))
    return found


def docstrings(tree: ast.Module) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        first = node.body[0] if node.body else None
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            found.append((first.lineno, "docstring が残っている"))
    return found


def problems(path: Path) -> list[tuple[int, str]]:
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        return sorted(comments(source) + docstrings(tree))
    except (SyntaxError, UnicodeDecodeError, tokenize.TokenError) as error:
        return [(1, f"Python として読めない: {error}")]


def run(context: Context) -> Result:
    files = tools.python_files(context.root)
    messages = tuple(f"{name}:{line}: {what}" for name in files for line, what in problems(context.root / name))
    if messages:
        return Result(NAME, False, len(files), (*messages, FIX))
    return Result(NAME, True, len(files))
