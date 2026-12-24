import re
import time
from pathlib import Path, PurePosixPath

from mechanized_agent_dev import cpp, gitio, scope, tools
from mechanized_agent_dev.checks.cpp_comments import TOKEN
from mechanized_agent_dev.checks.cpp_test_guards import is_test_file
from mechanized_agent_dev.checks.mutation_tally import REFUSED, UNBUILDABLE, tally
from mechanized_agent_dev.checks.python_mutation import Mutant, changed_lines, chosen, scratch
from mechanized_agent_dev.model import Context, Result

NAME = "cpp-mutation"
LIMIT = 10
SHORTEST = 10
KILLED = "killed"
ALIVE = "alive"
UNBUILT = "unbuilt"
NUMBER = "number"
SWAPS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"=="), "!=", "== を != に変えた"),
    (re.compile(r"!="), "==", "!= を == に変えた"),
    (re.compile(r"(?<= )<=(?= )"), ">", "<= を > に変えた"),
    (re.compile(r"(?<= )>=(?= )"), "<", ">= を < に変えた"),
    (re.compile(r"(?<= )<(?= )"), ">=", "< を >= に変えた"),
    (re.compile(r"(?<= )>(?= )"), "<=", "> を <= に変えた"),
    (re.compile(r"&&"), "||", "&& を || に変えた"),
    (re.compile(r"\|\|"), "&&", "|| を && に変えた"),
    (re.compile(r"(?<= )\+(?= )"), "-", "+ を - に変えた"),
    (re.compile(r"(?<= )-(?= )"), "+", "- を + に変えた"),
    (re.compile(r"(?<= )\*(?= )"), "+", "* を + に変えた"),
    (re.compile(r"\btrue\b"), "false", "true を false に変えた"),
    (re.compile(r"\bfalse\b"), "true", "false を true に変えた"),
)
WHOLE = re.compile(r"[0-9]+")
FIX = (
    "直し方: 示された行を、示されたとおりに変えると落ちるテストを足す(その行の振る舞いを確かめるテスト)。"
    "振る舞いを持たない行なら、その行を消す。"
    f"この検査は、変更した行の演算子と数を、多くて {LIMIT} か所、1か所ずつ変えてビルドし、テスト(ctest)を実行する。"
    "変えるとビルドできなくなる場所は、試した数に入れない"
)


def unsound(tests: str) -> str:
    return (
        "コードを変える前から、ファイルの写しの上でビルドかテストが通らないので、"
        "テストが変更を見つけるかを確かめられない。"
        f"直し方: {tests} の検査が落ちているなら、先にそれを直す。"
        "通っているなら、ビルドとテストが、実行する場所で変わるもの"
        "(git の管理の外のファイル、.git、環境変数)に頼らないようにする"
    )


def masked(source: str) -> tuple[str, list[tuple[int, int]]]:
    text, numbers = list(source), list[tuple[int, int]]()
    for match in TOKEN.finditer(source):
        if match.lastgroup == NUMBER:
            numbers.append(match.span())
            continue
        for index in range(match.start(), match.end()):
            text[index] = text[index] if text[index] == "\n" else " "
    return "".join(text), numbers


def swapped(code: str, swaps: tuple[tuple[re.Pattern[str], str, str], ...]) -> list[tuple[int, int, str, str]]:
    return [
        (match.start(), match.end(), replacement, what)
        for pattern, replacement, what in swaps
        for match in pattern.finditer(code)
    ]


def edits(source: str) -> list[tuple[int, int, str, str]]:
    code, numbers = masked(source)
    found = swapped(code, SWAPS)
    for start, end in numbers:
        literal = source[start:end]
        if WHOLE.fullmatch(literal):
            found.append((start, end, str(int(literal) + 1), f"{literal} を {int(literal) + 1} に変えた"))
    return sorted(found)


def placed(
    path: str, source: str, code: str, changes: list[tuple[int, int, str, str]], lines: frozenset[int] | None
) -> list[Mutant]:
    rows = code.splitlines()
    found = list[Mutant]()
    for start, end, replacement, what in changes:
        line = source.count("\n", 0, start) + 1
        directive = rows[line - 1].lstrip().startswith("#")
        if directive or (lines is not None and line not in lines):
            continue
        found.append(Mutant(path, line, what, source[:start] + replacement + source[end:]))
    return found


def mutants(path: str, source: str, lines: frozenset[int] | None) -> list[Mutant]:
    return placed(path, source, masked(source)[0], edits(source), lines)


def is_source(path: str) -> bool:
    return PurePosixPath(path).suffix in cpp.SUFFIXES and not is_test_file(path)


def tests_pass(directory: Path, limit: int) -> tuple[bool, float]:
    started = time.monotonic()
    code, _lines = cpp.run([str(cpp.tool("ctest")), "--test-dir", str(directory), "--timeout", str(limit)], directory)
    return code == 0, time.monotonic() - started


def rebuilt(build: cpp.Build, home: Path) -> bool:
    code, _lines = cpp.run([str(cpp.tool("cmake")), "--build", str(build.directory)], home)
    return code == 0


def verdict(directory: Path, home: str, build: cpp.Build, mutant: Mutant, limit: int) -> str:
    target = directory / mutant.path
    original = target.read_text(encoding="utf-8")
    target.write_text(mutant.source, encoding="utf-8")
    try:
        if not rebuilt(build, directory / home):
            return UNBUILT
        passed, _seconds = tests_pass(build.directory, limit)
        return ALIVE if passed else KILLED
    finally:
        target.write_text(original, encoding="utf-8")


def inside(path: str, home: str) -> bool:
    return home == "." or path.startswith(f"{home}/")


def survivors(directory: Path, home: str, picked: list[Mutant]) -> tuple[int, list[Mutant]] | None:
    mine = [mutant for mutant in picked if inside(mutant.path, home)]
    if not mine or not (directory / home / cpp.PROJECT).is_file():
        return 0, []
    build = cpp.assemble(directory / home)
    sound, seconds = tests_pass(build.directory, SHORTEST * 6) if build.ok else (False, 0.0)
    if not sound:
        return None
    limit = max(SHORTEST, round(seconds * 3) + 5)
    outcomes = [(mutant, verdict(directory, home, build, mutant, limit)) for mutant in mine]
    alive = [mutant for mutant, outcome in outcomes if outcome == ALIVE]
    return sum(1 for _mutant, outcome in outcomes if outcome != UNBUILT), alive


def run(context: Context) -> Result:
    root = context.root
    owned = scope.owned(context.config, context.language or "", context.changed)
    sources = [path for path in owned if is_source(path)]
    if not sources or cpp.missing("cmake", "ninja", "ctest") is not None:
        return Result(NAME, True, 0)
    before = context.before_ref if gitio.has_ref(root, context.before_ref) else tools.EMPTY_TREE
    after = "HEAD" if context.after == "head" else None
    tried, judged, alive = 0, 0, list[Mutant]()
    with scratch(root, after) as directory:
        if directory is None:
            return Result(NAME, True, 0)
        found = list[Mutant]()
        for path in sources:
            target = directory / path
            if target.is_file():
                lines = changed_lines(root, before, after, path)
                found.extend(mutants(path, target.read_text(encoding="utf-8"), lines))
        picked = chosen(found, LIMIT)
        for home in cpp.projects(context):
            mine = sum(inside(mutant.path, home) for mutant in picked)
            if not mine or not cpp.build(context, home).ok:
                continue
            seen = survivors(directory, home, picked)
            if seen is None:
                return Result(NAME, False, tried, (unsound("ctest"),))
            judged += mine
            tried += seen[0]
            alive.extend(seen[1])
    reasons = ((REFUSED, judged - tried), (UNBUILDABLE, len(picked) - judged))
    notes = tally(len(found), len(picked), len(picked), reasons, None)
    if not alive:
        return Result(NAME, True, tried, notes)
    messages = tuple(f"コードを変えてもテストが落ちない: {mutant.path}:{mutant.line} {mutant.what}" for mutant in alive)
    return Result(NAME, False, tried, (*messages, *notes, FIX))
