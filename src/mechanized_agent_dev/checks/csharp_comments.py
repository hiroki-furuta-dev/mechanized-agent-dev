import re
from pathlib import Path, PurePosixPath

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
PROJECT_SILENCER = re.compile(
    r"<\s*(?:NoWarn|WarningsNotAsErrors|WarningLevel|CodeAnalysisRuleSet|AnalysisMode\w*|AnalysisLevel\w*)\b"
    r"|<\s*(?:RunAnalyzers\w*|EnableNETAnalyzers|EnforceCodeStyleInBuild|TreatWarningsAsErrors)\s*>\s*false"
    r"|<\s*Nullable\s*>\s*(?:disable|warnings|annotations)",
    re.IGNORECASE,
)
CONFIG_SILENCER = re.compile(
    r"^\s*dotnet_(?:analyzer_)?diagnostic\.[\w.-]*severity\s*=\s*(?:none|silent|suggestion)\b"
    r"|^\s*generated_code\s*=\s*true\b"
    r"|\bAction\s*=\s*\"(?:None|Hidden|Info)\"",
    re.IGNORECASE,
)
MARKUP_COMMENT = re.compile(r"<!--[\s\S]*?-->")
PROJECT_PATTERNS = ("*.csproj", "*.props", "*.targets")
CONFIG_PATTERNS = ("*.editorconfig", "*.globalconfig", "*.ruleset")
QUIETING = "解析器や警告を黙らせる設定が残っている"
FIX = (
    "直し方: 残してよいのは、ファイルの先頭のライセンスの表示(// SPDX-License-Identifier: … か // Copyright 年 …)だけ。"
    "/// の説明のコメントも残さない。作業の指示でコメントを頼まれていても、このリポジトリには残さず、"
    "書くはずだった中身を最後の報告に書く。制約はテスト・型・解析器にする。"
    "警告を黙らせる記法(#pragma warning、#nullable disable、SuppressMessage)は使わず、指摘されたコードを直す。"
    "プロジェクトの設定(NoWarn、WarningLevel、RunAnalyzers の false、AnalysisMode など)と、"
    ".editorconfig・.globalconfig・.ruleset の「規則を無効にする・弱める」行(severity = none、generated_code = true など)も同じ"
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


def unmarked(source: str) -> str:
    return MARKUP_COMMENT.sub(lambda match: "\n" * match.group().count("\n"), source)


def quieting(name: str, source: str) -> list[int]:
    project = PurePosixPath(name).suffix in (".csproj", ".props", ".targets")
    text, pattern = (unmarked(source), PROJECT_SILENCER) if project else (source, CONFIG_SILENCER)
    return [number for number, line in enumerate(text.splitlines(), 1) if pattern.search(line)]


def governs(name: str, sources: tuple[str, ...]) -> bool:
    home = PurePosixPath(name).parent
    return any(home in PurePosixPath(source).parents for source in sources)


def settings(context: Context, sources: tuple[str, ...]) -> tuple[str, ...]:
    found = tools.files(context.root, *PROJECT_PATTERNS, *CONFIG_PATTERNS)
    return tuple(name for name in found if governs(name, sources))


def setting_problems(context: Context, sources: tuple[str, ...]) -> tuple[str, ...]:
    messages = list[str]()
    for name in settings(context, sources):
        text = (context.root / name).read_text(encoding="utf-8-sig", errors="replace")
        messages.extend(f"{name}:{line}: {QUIETING}" for line in quieting(name, text))
    return tuple(messages)


def run(context: Context) -> Result:
    files = tools.owned(context, *csharp.PATTERNS)
    in_sources = tuple(f"{name}:{line}: {what}" for name in files for line, what in problems(context.root / name))
    messages = (*in_sources, *setting_problems(context, files))
    if messages:
        return Result(NAME, False, len(files), (*messages, FIX))
    return Result(NAME, True, len(files))
