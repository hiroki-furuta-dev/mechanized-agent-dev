import re
from pathlib import Path

from mechanized_agent_dev import comment_scan, csharp, tools
from mechanized_agent_dev.model import Context, Result

NAME = "csharp-comments"
LICENSE = re.compile(r"// (SPDX-License-Identifier: \S+|Copyright (\(c\) |© )?\d{4}\b.*)")
TOKEN = re.compile(
    r"""
      (?P<line>//[^\n]*)
    | (?P<block>/\*[\s\S]*?\*/)
    | (?P<raw>\$*(?P<mark>\"{3,})[\s\S]*?(?P=mark)(?!\"))
    | (?P<rawopen>\$*\"{3,})
    | (?P<text>(?:\$@|@\$|@)"(?:""|[^"])*"|\$?"(?:\\[\s\S]|[^"\\\n])*"|'(?:\\[\s\S]|[^'\\\n])*')
    | (?P<open>/\*|"|')
    """,
    re.VERBOSE,
)
SILENCER = re.compile(
    r"^[ \t]*\#[ \t]*(?:pragma[ \t]+warning|nullable[ \t]+disable)\b|\bSuppressMessage(?:Attribute)?\b", re.MULTILINE
)
FIX = (
    "直し方: 残してよいのは、ファイルの先頭のライセンスの表示(// SPDX-License-Identifier: … か // Copyright 年 …)だけ。"
    "/// の説明のコメントも残さない。作業の指示でコメントを頼まれていても、このリポジトリには残さず、"
    "書くはずだった中身を最後の報告に書く。制約はテスト・型・解析器にする。"
    "警告を黙らせる記法(#pragma warning、#nullable disable、SuppressMessage)は使わず、指摘されたコードを直す"
)


def blank(match: re.Match[str]) -> str:
    return '""' + "\n" * match.group().count("\n")


def code_only(source: str) -> str:
    return TOKEN.sub(blank, source)


def silencers(source: str) -> list[tuple[int, str]]:
    text = code_only(source)
    return [
        (text.count("\n", 0, match.start()) + 1, "警告を黙らせる記法が残っている") for match in SILENCER.finditer(text)
    ]


def problems(path: Path) -> list[tuple[int, str]]:
    try:
        source = path.read_text(encoding="utf-8-sig")
        return sorted(comment_scan.comments(source, TOKEN, LICENSE) + silencers(source))
    except (comment_scan.Unreadable, UnicodeDecodeError) as error:
        return [(1, f"C# として読めない: {error}")]


def run(context: Context) -> Result:
    files = tools.owned(context, *csharp.PATTERNS)
    messages = tuple(f"{name}:{line}: {what}" for name in files for line, what in problems(context.root / name))
    if messages:
        return Result(NAME, False, len(files), (*messages, FIX))
    return Result(NAME, True, len(files))
