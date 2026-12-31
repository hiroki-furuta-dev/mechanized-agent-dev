import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from mechanized_agent_dev import gitio

FILE = "docs/GLOSSARY.md"
TERM = "語"
DEFINITION = "定義"
NAME = "正式名"
AVOID = "避ける語"
EXAMPLE = "例"
COUNTEREXAMPLE = "反例"
REQUIRED = (TERM, DEFINITION, NAME, AVOID)
FILLED = (TERM, DEFINITION, NAME)
SAMPLE = (
    "| 語 | 定義 | 正式名 | 避ける語 | 例 | 反例 |",
    "| --- | --- | --- | --- | --- | --- |",
    "| 会員 | 登録を済ませ、注文できる人 | member | user, customer | 退会していない登録者 | 登録せずに見ている人 |",
    "| 注文 | 会員が確定した購入の申し込み | order | - | 支払い待ちの申し込み | かごに入れただけの商品 |",
)
HOW_TO_WRITE = (
    f"{FILE} には、次の見本の形の表で、1つの語を1行で書く。"
    f"{TERM}・{DEFINITION}・{NAME}・{AVOID}の列は必ず置く。{EXAMPLE}と{COUNTEREXAMPLE}の列は無くてもよい。"
    f"{NAME}は、コードの識別子に使う名前。{AVOID}は、代わりに使ってはいけない名前で、読点かカンマで区切り、無ければ - と書く"
)
GUIDE = (HOW_TO_WRITE, *SAMPLE)
ABSENT = (f"用語集({FILE})はまだ無い。置くと、識別子の中の{AVOID}を uv run mad check が止める", *GUIDE)
PROVISIONAL = "用語集の変更は暫定承認として通した。確認して直す点があれば後で伝える"
NO_TABLE = "語の表が無い"
NONE = "なし"
BLANKS = frozenset({"", "-", "–", "—", "―", "ー", NONE})
DELIMITER = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*")
FENCE = re.compile(r"\s*(```|~~~)")
EDGE = re.compile(r"^\||(?<!\\)\|$")
BAR = re.compile(r"(?<!\\)\|")
SEPARATOR = re.compile(r"[,\uff0c\u3001;\uff1b/\uff0f]|<br\s*/?>")
WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+|[^\W\dA-Za-z_]+")


@dataclass(frozen=True)
class Term:
    term: str
    definition: str
    name: str
    avoid: tuple[str, ...]
    example: str = ""
    counterexample: str = ""


@dataclass(frozen=True)
class Glossary:
    terms: tuple[Term, ...] = ()
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class Changes:
    added: tuple[Term, ...]
    changed: tuple[tuple[Term, Term], ...]
    removed: tuple[Term, ...]


@dataclass(frozen=True)
class Hit:
    avoid: str
    term: Term


@dataclass(frozen=True)
class Table:
    line: int
    header: tuple[str, ...]
    rows: tuple[tuple[int, tuple[str, ...]], ...]


def decoded(data: bytes | None) -> str | None:
    return None if data is None else data.decode("utf-8-sig", errors="replace")


def text_at(root: Path, ref: str | None) -> str | None:
    if ref is not None:
        return decoded(gitio.blob(root, f"{ref}:{FILE}"))
    path = root / FILE
    return decoded(path.read_bytes()) if path.is_file() else None


def words(name: str) -> tuple[str, ...]:
    return tuple(found.group().casefold() for found in WORD.finditer(name))


def folded(name: str) -> str:
    return name.strip("_@").casefold()


def same(left: str, right: str) -> bool:
    return words(left) == words(right) or folded(left) == folded(right)


def cells(line: str) -> tuple[str, ...]:
    return tuple(part.replace("\\|", "|").strip() for part in BAR.split(EDGE.sub("", line.strip())))


def visible(text: str) -> list[str]:
    kept, opened = list[str](), ""
    for line in text.splitlines():
        found = FENCE.match(line)
        mark = "" if found is None else found.group(1)
        kept.append("" if opened or mark else line)
        if mark:
            opened = "" if opened == mark else opened or mark
    return kept


def tables(text: str) -> tuple[tuple[Table, ...], tuple[int, ...]]:
    lines = visible(text)
    found, strays, inside = list[Table](), list[int](), False
    for number, (line, following) in enumerate(pairwise([*lines, ""]), 1):
        if "|" not in line:
            inside = False
        elif not inside and DELIMITER.fullmatch(following):
            found.append(Table(number, cells(line), ()))
            inside = True
        elif inside and not DELIMITER.fullmatch(line):
            last = found[-1]
            found[-1] = Table(last.line, last.header, (*last.rows, (number, cells(line))))
        elif not inside and line.lstrip().startswith("|"):
            strays.append(number)
    return tuple(found), tuple(strays)


def listed(cell: str) -> tuple[str, ...]:
    found = (part.strip().strip("`").strip() for part in SEPARATOR.split(cell))
    return tuple(part for part in found if part not in BLANKS)


def filled(cell: str) -> str:
    text = cell.strip("`").strip()
    return "" if text in BLANKS else text


def header_problem(table: Table) -> str | None:
    missing = [column for column in REQUIRED if column not in table.header]
    if missing:
        return f"{table.line} 行目の表に、列が足りない: {'、'.join(missing)}"
    twice = sorted({column for column in table.header if table.header.count(column) > 1})
    return f"{table.line} 行目の表に、同じ列が2つある: {'、'.join(twice)}" if twice else None


def by_column(header: tuple[str, ...], row: tuple[str, ...]) -> dict[str, str]:
    return {column: row[index] for index, column in enumerate(header)}


def row_problem(number: int, header: tuple[str, ...], row: tuple[str, ...]) -> str | None:
    if len(row) != len(header):
        return f"{number} 行目の列の数({len(row)})が、見出し({len(header)})と違う(中身の | は \\| と書く)"
    pairs = by_column(header, row)
    empty = [column for column in FILLED if not filled(pairs[column])]
    if empty:
        return f"{number} 行目の {'、'.join(empty)} が空"
    unusable = [name for name in (pairs[NAME], *listed(pairs[AVOID])) if not words(name)]
    return f"{number} 行目に、識別子に使える文字が無い名前がある: {'、'.join(unusable)}" if unusable else None


def term_of(header: tuple[str, ...], row: tuple[str, ...]) -> Term:
    pairs = by_column(header, row)
    return Term(
        term=filled(pairs[TERM]),
        definition=filled(pairs[DEFINITION]),
        name=filled(pairs[NAME]),
        avoid=listed(pairs[AVOID]),
        example=filled(pairs.get(EXAMPLE, "")),
        counterexample=filled(pairs.get(COUNTEREXAMPLE, "")),
    )


def repeated(column: str, names: Sequence[tuple[str, str]]) -> Iterator[str]:
    for index, (name, owner) in enumerate(names):
        earlier = next((pair for pair in names[:index] if same(pair[0], name)), None)
        if earlier is not None:
            yield f"{column}が重複している: {name}({owner} の行と {earlier[1]} の行)"


def clashes(terms: Sequence[Term]) -> tuple[str, ...]:
    avoided = [(word, term.term) for term in terms for word in term.avoid]
    crossed = (
        f"{NAME}と{AVOID}が衝突している: {word}({owner} の{AVOID}で、{term.term} の{NAME})"
        for word, owner in avoided
        for term in terms
        if same(word, term.name)
    )
    return (
        *repeated(TERM, [(term.term, term.term) for term in terms]),
        *repeated(NAME, [(term.name, term.term) for term in terms]),
        *repeated(AVOID, avoided),
        *crossed,
    )


def parse(text: str) -> Glossary:
    found, strays = tables(text)
    problems, terms = list[str](), list[Term]()
    if strays:
        problems.append(f"{strays[0]} 行目の表に、見出しの行と区切りの行(| --- |)が無い")
    elif not found:
        problems.append(NO_TABLE)
    for table in found:
        wrong = header_problem(table)
        if wrong is not None:
            problems.append(wrong)
            continue
        for number, row in table.rows:
            broken = row_problem(number, table.header, row)
            if broken is None:
                terms.append(term_of(table.header, row))
            else:
                problems.append(broken)
    return Glossary(tuple(terms), (*problems, *clashes(terms)))


def read(text: str | None) -> Glossary:
    return Glossary() if text is None else parse(text)


def spans(name: str, identifier: str) -> Iterator[tuple[int, int]]:
    wanted, parts = words(name), words(identifier)
    if folded(name) == folded(identifier):
        yield 0, len(parts)
    for start in range(len(parts)):
        if parts[start : start + len(wanted)] == wanted:
            yield start, start + len(wanted)


def hits(identifier: str, terms: Sequence[Term]) -> tuple[Hit, ...]:
    avoided = [(span, Hit(word, term)) for term in terms for word in term.avoid for span in spans(word, identifier)]
    known = [*(span for span, _hit in avoided), *(span for term in terms for span in spans(term.name, identifier))]
    return tuple(
        dict.fromkeys(
            hit
            for span, hit in avoided
            if not any(other != span and other[0] <= span[0] and span[1] <= other[1] for other in known)
        )
    )


def compare(before: Sequence[Term], after: Sequence[Term]) -> Changes:
    old, new = {term.term: term for term in before}, {term.term: term for term in after}
    return Changes(
        added=tuple(term for key, term in new.items() if key not in old),
        changed=tuple((old[key], term) for key, term in new.items() if key in old and old[key] != term),
        removed=tuple(term for key, term in old.items() if key not in new),
    )


def fields(term: Term) -> tuple[tuple[str, str], ...]:
    return (
        (NAME, term.name),
        (DEFINITION, term.definition),
        (AVOID, "、".join(term.avoid) or NONE),
        (EXAMPLE, term.example or NONE),
        (COUNTEREXAMPLE, term.counterexample or NONE),
    )


def described(term: Term) -> tuple[str, ...]:
    optional = {EXAMPLE, COUNTEREXAMPLE}
    return tuple(f"  - {label}: {text}" for label, text in fields(term) if label not in optional or text != NONE)


def altered(before: Term, after: Term) -> tuple[str, ...]:
    now = dict(fields(after))
    return tuple(f"  - {label}: {old} → {now[label]}" for label, old in fields(before) if old != now[label])


def listing(terms: Sequence[Term]) -> tuple[str, ...]:
    return (
        f"用語集({FILE}): {len(terms)}語",
        *(line for term in terms for line in (f"- {term.term}", *described(term))),
    )


def summary(before: str | None, after: str | None) -> tuple[str, ...]:
    old, new = read(before), read(after)
    found = compare(old.terms, new.terms)
    counts = f"追加 {len(found.added)}件、変更 {len(found.changed)}件、削除 {len(found.removed)}件"
    unread = [
        side
        for side, text, glossary in (("比較元", before, old), ("今", after, new))
        if text is not None and glossary.problems
    ]
    return (
        f"用語集({FILE})の変更: {counts}",
        *((f"- {FILE} が無くなった(語の検査は働かない)",) if before is not None and after is None else ()),
        *(f"- {side}の用語集に書式の誤りがあり、読めた行だけを比べた" for side in unread),
        *(line for term in found.added for line in (f"- 追加: {term.term}", *described(term))),
        *(line for old_term, term in found.changed for line in (f"- 変更: {term.term}", *altered(old_term, term))),
        *(line for term in found.removed for line in (f"- 削除: {term.term}", *described(term))),
    )
