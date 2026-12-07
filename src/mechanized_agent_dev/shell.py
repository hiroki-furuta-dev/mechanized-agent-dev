import shlex
from collections.abc import Iterator, Sequence

SEPARATORS = frozenset(";|&()")
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
SUBSTITUTIONS = ("$(", "`")
DEPTH = 5


def words(text: str) -> list[str] | None:
    lexer = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return None


def split(tokens: Sequence[str]) -> Iterator[list[str]]:
    current: list[str] = []
    for token in tokens:
        if token and set(token) <= SEPARATORS:
            if current:
                yield current
            current = []
        else:
            current.append(token)
    if current:
        yield current


def base(word: str) -> str:
    return word.rsplit("/", 1)[-1]


def nested(command: Sequence[str]) -> Iterator[str]:
    for index, word in enumerate(command):
        if any(mark in word for mark in SUBSTITUTIONS):
            yield word.replace("$(", " ; ").replace("`", " ; ").replace(")", " ; ")
        if word == "-c" and index + 1 < len(command) and any(base(before) in SHELLS for before in command[:index]):
            yield command[index + 1]
    if command and base(command[0]) == "eval":
        yield " ".join(command[1:])


def commands(text: str, depth: int = DEPTH) -> list[list[str]] | None:
    tokens = words(text)
    if tokens is None:
        return None
    found: list[list[str]] = []
    for command in split(tokens):
        found.append(command)
        if depth <= 0:
            continue
        for inner in nested(command):
            deeper = commands(inner, depth - 1)
            if deeper is None:
                return None
            found.extend(deeper)
    return found
