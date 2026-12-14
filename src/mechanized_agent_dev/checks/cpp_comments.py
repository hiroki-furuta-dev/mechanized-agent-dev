import re
from pathlib import Path

from mechanized_agent_dev import cpp, tools
from mechanized_agent_dev.model import Context, Result

NAME = "cpp-comments"
LICENSE = re.compile(r"// (SPDX-License-Identifier: \S+|Copyright (\(c\) |© )?\d{4}\b.*)")
TOKEN = re.compile(
    r"""
      (?P<line>//(?:\\[ \t\r]*\n|[^\n])*)
    | (?P<block>/\*[\s\S]*?\*/)
    | (?P<raw>(?<![A-Za-z0-9_])(?:u8|u|U|L)?R"(?P<mark>[^()\\\s]{0,16})\([\s\S]*?\)(?P=mark)")
    | (?P<rawopen>(?<![A-Za-z0-9_])(?:u8|u|U|L)?R")
    | (?P<number>(?<![A-Za-z0-9_])\.?[0-9](?:'?[A-Za-z0-9_.])*)
    | (?P<text>"(?:\\[\s\S]|[^"\\\n])*"|'(?:\\[\s\S]|[^'\\\n])*')
    | (?P<open>/\*|"|')
    """,
    re.VERBOSE,
)
OPEN = {"rawopen": "生の文字列", "/*": "コメント", '"': "引用符", "'": "引用符"}
FIX = (
    "直し方: 残してよいのは、ファイルの先頭のライセンスの表示(// SPDX-License-Identifier: … か // Copyright 年 …)だけ。"
    "作業の指示でコメントを頼まれていても、このリポジトリには残さず、書くはずだった中身を最後の報告に書く。"
    "制約はテスト・型・lint にする。clang-tidy の抑止(NOLINT)と clang-format off もコメントなので残せない。"
    "採らなかった案と理由は決定の記録に書く。どれでもなければ消す"
)


class Unreadable(Exception):
    pass


def comments(source: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    in_header, last = True, 0
    for match in TOKEN.finditer(source):
        kind, line = str(match.lastgroup), source.count("\n", 0, match.start()) + 1
        in_header = in_header and not source[last : match.start()].strip()
        last = match.end()
        if kind in ("rawopen", "open"):
            raise Unreadable(f"{line} 行目の{OPEN.get(kind, OPEN.get(match.group(), ''))}が閉じていない")
        if kind == "block" or (kind == "line" and not (in_header and LICENSE.fullmatch(match.group().rstrip()))):
            found.append((line, "コメントが残っている"))
        in_header = in_header and kind == "line"
    return found


def problems(path: Path) -> list[tuple[int, str]]:
    try:
        return comments(path.read_text(encoding="utf-8"))
    except (Unreadable, UnicodeDecodeError) as error:
        return [(1, f"C++ として読めない: {error}")]


def run(context: Context) -> Result:
    files = tools.owned(context, *cpp.PATTERNS)
    messages = tuple(f"{name}:{line}: {what}" for name in files for line, what in problems(context.root / name))
    if messages:
        return Result(NAME, False, len(files), (*messages, FIX))
    return Result(NAME, True, len(files))
