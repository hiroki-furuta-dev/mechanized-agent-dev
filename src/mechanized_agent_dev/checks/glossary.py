import ast
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace

from mechanized_agent_dev import boundary, cpp, csharp, glossary, scope, tools
from mechanized_agent_dev.checks.cpp_comments import TOKEN as CPP_TOKEN
from mechanized_agent_dev.checks.csharp_comments import TOKEN as CSHARP_TOKEN
from mechanized_agent_dev.checks.csharp_comments import blank
from mechanized_agent_dev.checks.python_comments import PATTERNS as PYTHON_PATTERNS
from mechanized_agent_dev.checks.secrets import content
from mechanized_agent_dev.glossary import Term
from mechanized_agent_dev.model import Context, Result

NAME = "glossary"
IDENTIFIER = re.compile(r"(?<!\w)@?[^\W\d]\w*")
DIRECTIVE = re.compile(
    r"^[ \t]*#[ \t]*(?:(?:include|include_next|error|warning|pragma|line|region|endregion|nullable)\b.*|[a-z]+\b)",
    re.MULTILINE,
)
CPP_KEYWORDS = frozenset(
    "alignas alignof and and_eq asm auto bitand bitor bool break case catch char char8_t char16_t char32_t class compl "
    "concept const consteval constexpr constinit const_cast continue co_await co_return co_yield decltype default delete "
    "do double dynamic_cast else enum explicit export extern false final float for friend goto if import inline int long "
    "module mutable namespace new noexcept not not_eq nullptr operator or or_eq override private protected public "
    "register reinterpret_cast requires return short signed sizeof static static_assert static_cast struct switch "
    "template this thread_local throw true try typedef typeid typename union unsigned using virtual void volatile "
    "wchar_t while xor xor_eq".split()
)
CSHARP_KEYWORDS = frozenset(
    "abstract add alias and as ascending async await base bool break by byte case catch char checked class const continue "
    "decimal default delegate descending do double dynamic else enum equals event explicit extern false file finally "
    "fixed float for foreach from get global goto group if implicit in init int interface internal into is join let "
    "lock long managed nameof namespace new nint not notnull nuint null object on operator or orderby out override "
    "params partial private protected public readonly record ref remove required return sbyte scoped sealed select set "
    "short sizeof stackalloc static string struct switch this throw true try typeof uint ulong unchecked unmanaged "
    "unsafe ushort using value var virtual void volatile when where while with yield".split()
)
FIX = (
    f"直し方: 識別子の中の{glossary.AVOID}を、示した{glossary.NAME}に変える。"
    f"語の意味は uv run mad glossary で引ける。示した語とは別のものを指すなら、{glossary.FILE} にその語を足し、"
    f"その{glossary.NAME}を識別子に使う。外部のライブラリが決めた名前で変えられないなら、"
    f"{glossary.AVOID}を、より狭い複合語に書き換える(用語集の変更は、まとめとして人に見える)"
)

PLACED = (
    ast.stmt,
    ast.expr,
    ast.arg,
    ast.keyword,
    ast.alias,
    ast.excepthandler,
    ast.pattern,
    ast.type_param,
)

Named = tuple[int, str]


@dataclass(frozen=True)
class Reader:
    patterns: tuple[str, ...]
    identifiers: Callable[[str], Iterator[Named]]


def texts(value: object) -> tuple[str, ...]:
    return (value,) if isinstance(value, str) else boundary.strings(value) or ()


def names(text: str) -> Iterator[str]:
    return (found.group() for found in IDENTIFIER.finditer(text))


def python_identifiers(source: str) -> Iterator[Named]:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) or not isinstance(node, PLACED):
            continue
        line = node.end_lineno if isinstance(node, ast.Attribute) else node.lineno
        for value in dict[str, object](ast.iter_fields(node)).values():
            yield from ((line or node.lineno, name) for text in texts(value) for name in names(text))


def code_identifiers(token: re.Pattern[str], keywords: frozenset[str]) -> Callable[[str], Iterator[Named]]:
    def found(source: str) -> Iterator[Named]:
        code = DIRECTIVE.sub("", token.sub(blank, source))
        for number, line in enumerate(code.split("\n"), 1):
            yield from ((number, name) for name in names(line) if name not in keywords)

    return found


READERS = {
    "python": Reader(PYTHON_PATTERNS, python_identifiers),
    "cpp": Reader(cpp.PATTERNS, code_identifiers(CPP_TOKEN, CPP_KEYWORDS)),
    "csharp": Reader(csharp.PATTERNS, code_identifiers(CSHARP_TOKEN, CSHARP_KEYWORDS)),
}


def problems(path: str, source: str, reader: Reader, terms: Sequence[Term]) -> tuple[str, ...]:
    try:
        named = sorted(set(reader.identifiers(source)))
    except SyntaxError as error:
        return (f"{path}:{error.lineno or 1}: 読めないので、{glossary.AVOID}を調べられない: {error.msg}",)
    return tuple(
        f"{path}:{line}: {name} に{glossary.AVOID}「{hit.avoid}」がある。"
        f"{glossary.NAME}「{hit.term.name}」を使う(語: {hit.term.term}、定義: {hit.term.definition})"
        for line, name in named
        for hit in glossary.hits(name, terms)
    )


def examine(context: Context, terms: Sequence[Term]) -> tuple[int, tuple[str, ...]]:
    count, messages = 0, list[str]()
    for language in scope.languages(context.config):
        reader = READERS[language]
        for path in tools.owned(replace(context, language=language), *reader.patterns):
            source = glossary.decoded(content(context.root, path, context.after))
            if source is not None:
                count += 1
                messages.extend(problems(path, source, reader, terms))
    return count, tuple(messages)


def run(context: Context) -> Result:
    text = glossary.decoded(content(context.root, glossary.FILE, context.after))
    before = glossary.text_at(context.root, context.before_ref) if glossary.FILE in context.changed else None
    changed = text != before and glossary.FILE in context.changed
    changes = glossary.summary(before, text) if changed else ()
    accepted = (*changes, glossary.PROVISIONAL) if changed else ()
    if text is None:
        return Result(NAME, True, 0, accepted)
    found = glossary.parse(text)
    if found.problems:
        broken = (f"{glossary.FILE}: {problem}" for problem in found.problems)
        return Result(NAME, False, 1, (*broken, "直し方: 用語集を次の形に直す。", *glossary.GUIDE, *changes))
    count, messages = examine(context, found.terms)
    if messages:
        return Result(NAME, False, count, (*messages, FIX, *accepted))
    return Result(NAME, True, count, accepted)
