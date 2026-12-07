import ast
import io
import re
import tokenize
from pathlib import Path

from mechanized_agent_dev import tools
from mechanized_agent_dev.model import Context, Result

NAME = "comments"
SHEBANG = re.compile(r"#!\s*/\S+")
LICENSE = re.compile(r"# (SPDX-License-Identifier: \S+|Copyright (\(c\) |© )?\d{4}\b.*)")
HEADER_TOKENS = frozenset({tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.ENCODING})
PATTERNS = ("*.py", "*.pyi")
DOC_ATTRIBUTE = "__doc__"
FIX = (
    "直し方: 残してよいのは shebang とライセンスの表示だけ。作業の指示でコメントを頼まれていても、このリポジトリには残さず、"
    "書くはずだった中身を最後の報告に書く。制約はテスト・型・lint にする。"
    "使い方は引数の説明(--help)とエラー文に書く。採らなかった案と理由は決定の記録に書く。どれでもなければ消す"
)


def allowed(text: str, line: int, in_header: bool) -> bool:
    if line == 1 and SHEBANG.match(text):
        return True
    return in_header and LICENSE.fullmatch(text) is not None


def comments(source: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    in_header = True
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        in_header = in_header and token.type in HEADER_TOKENS
        if token.type == tokenize.COMMENT and not allowed(token.string, token.start[0], in_header):
            found.append((token.start[0], "コメントが残っている"))
    return found


def names_doc(target: ast.expr) -> bool:
    return (isinstance(target, ast.Name) and target.id == DOC_ATTRIBUTE) or (
        isinstance(target, ast.Attribute) and target.attr == DOC_ATTRIBUTE
    )


def assigned(node: ast.AST) -> list[ast.expr]:
    if isinstance(node, ast.Assign):
        return node.targets
    return [node.target] if isinstance(node, ast.AnnAssign | ast.AugAssign) else []


def docstrings(tree: ast.Module) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            found.append((node.lineno, "docstring か、文字列だけの文が残っている"))
        if isinstance(node, ast.stmt) and any(names_doc(target) for target in assigned(node)):
            found.append((node.lineno, f"{DOC_ATTRIBUTE} への代入が残っている"))
    return found


def problems(path: Path) -> list[tuple[int, str]]:
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        return sorted(comments(source) + docstrings(tree))
    except (SyntaxError, UnicodeDecodeError, tokenize.TokenError) as error:
        return [(1, f"Python として読めない: {error}")]


def run(context: Context) -> Result:
    files = tools.files(context.root, *PATTERNS)
    messages = tuple(f"{name}:{line}: {what}" for name in files for line, what in problems(context.root / name))
    if messages:
        return Result(NAME, False, len(files), (*messages, FIX))
    return Result(NAME, True, len(files))
