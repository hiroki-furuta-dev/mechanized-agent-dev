from collections.abc import Mapping
from pathlib import PurePosixPath

from mechanized_agent_dev import scope, tools
from mechanized_agent_dev.model import Context, Result

NAME = "language-scope"
OTHER_SOURCES = frozenset(
    ".c .h .cc .cpp .cxx .hh .hpp .hxx .cs .java .kt .kts .scala .go .rs .swift .m .mm .js .jsx .mjs .cjs .ts .tsx "
    ".rb .php .pl .lua .sh .bash .zsh .ps1 .bat .cmd .dart .ex .exs .hs .fs .vb .jl .zig".split()
)
FIX = (
    "直し方: ファイルを、その言語に割り当てた場所へ移すか、消す。"
    "場所の割り当て(languages)と、検査の外に置く場所(unchecked)は pyproject.toml の [tool.mad] にあり、変えるのは人だけ。"
    "割り当てを変える必要があるなら、作業を止めて、変えたい中身と理由を報告に書く"
)


def suffix(path: str) -> str:
    return PurePosixPath(path).suffix.lower()


def is_source(path: str, owned: Mapping[str, frozenset[str]]) -> bool:
    found = suffix(path)
    return found in OTHER_SOURCES or any(found in suffixes for suffixes in owned.values())


def problem(context: Context, path: str, owned: Mapping[str, frozenset[str]]) -> str | None:
    found = scope.owner(context.config, path)
    if found is None:
        return f"{path}: どの言語にも割り当てられていない場所にソースがある(検査がかからない)"
    if found != scope.UNCHECKED and suffix(path) not in owned.get(found, frozenset()):
        return f"{path}: {found} に割り当てた場所に、{found} の検査が見ない種類のソースがある(検査がかからない)"
    return None


def run(context: Context, owned: Mapping[str, frozenset[str]]) -> Result:
    if not scope.assignments(context.config):
        return Result(NAME, True, 0)
    sources = tuple(path for path in tools.files(context.root) if is_source(path, owned))
    problems = tuple(found for found in (problem(context, path, owned) for path in sources) if found is not None)
    if problems:
        return Result(NAME, False, len(sources), (*problems, FIX))
    outside = tuple(
        f"検査の外に置いた場所: {entry}({sum(1 for path in sources if scope.covers(entry, path))}件のソース)"
        for entry in context.config.unchecked
    )
    return Result(NAME, True, len(sources), outside)
