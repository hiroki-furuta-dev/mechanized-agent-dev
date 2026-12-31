import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from mechanized_agent_dev import csharp, gitio, scope, tools
from mechanized_agent_dev.checks.cpp_mutation import (
    ALIVE,
    KILLED,
    SWAPS,
    UNBUILT,
    WHOLE,
    inside,
    placed,
    swapped,
    unsound,
)
from mechanized_agent_dev.checks.csharp_comments import TOKEN
from mechanized_agent_dev.checks.csharp_test_guards import is_test_file
from mechanized_agent_dev.checks.mutation_tally import REFUSED, UNBUILDABLE, Findings, Mutant, conclude, tally
from mechanized_agent_dev.checks.python_mutation import changed_lines, scratch, selected
from mechanized_agent_dev.model import Context, Result

NAME = "csharp-mutation"
LIMIT = 20
SHORTEST = 30
SLOWEST = 900
PATTERNS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\bis not\b"), "is", "is not を is に変えた"),
    (re.compile(r"\bis\b(?! not\b)"), "is not", "is を is not に変えた"),
)
NUMBER = re.compile(r"(?<![A-Za-z0-9_])(?:(?<!\.)\.)?[0-9](?:(?<=[0-9][eE])[+-]|[A-Za-z0-9_]|\.(?=[0-9]))*")
FIX = (
    "直し方: 示された行を、示されたとおりに変えると落ちるテストを足す(その行の振る舞いを確かめるテスト)。"
    "振る舞いを持たない行なら、その行を消す。"
    f"この検査は、変更した行の演算子と数を、1行に1か所、1回に多くて {LIMIT} か所、1か所ずつ変えてビルドし、テスト(dotnet test)を実行する。"
    "変えるとビルドできなくなる場所は、試した数に入れない"
)


@dataclass(frozen=True)
class Trial:
    target: str
    build: csharp.Build
    limit: int


def masked(source: str) -> str:
    return TOKEN.sub(lambda match: re.sub(r"[^\n]", " ", match.group()), source)


def edits(code: str) -> list[tuple[int, int, str, str]]:
    found = swapped(code, (*SWAPS, *PATTERNS))
    for match in NUMBER.finditer(code):
        literal = match.group()
        if WHOLE.fullmatch(literal):
            found.append((*match.span(), str(int(literal) + 1), f"{literal} を {int(literal) + 1} に変えた"))
    return sorted(found)


def mutants(path: str, source: str, lines: frozenset[int] | None) -> list[Mutant]:
    code = masked(source)
    return placed(path, source, code, edits(code), lines)


def read(target: Path) -> str | None:
    try:
        return target.read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeDecodeError):
        return None


def is_source(path: str) -> bool:
    return PurePosixPath(path).suffix in csharp.SUFFIXES and not is_test_file(path)


def tests_pass(directory: Path, target: str, build: csharp.Build, limit: int) -> tuple[bool, float]:
    started = time.monotonic()
    command = [str(csharp.tool()), "test", target, "--no-build"]
    try:
        code, _lines = csharp.run(command, directory, build.directory, limit)
    except subprocess.TimeoutExpired:
        return False, time.monotonic() - started
    return code == 0, time.monotonic() - started


def rebuilt(directory: Path, target: str, build: csharp.Build) -> bool:
    command = [str(csharp.tool()), "build", target, "--no-restore", *csharp.LENIENT]
    code, _lines = csharp.run(command, directory, build.directory)
    return code == 0


def home(target: str) -> str:
    return str(PurePosixPath(target).parent)


def outcome(directory: Path, trials: list[Trial], path: str) -> str:
    for trial in sorted(trials, key=lambda trial: not inside(path, home(trial.target))):
        if not rebuilt(directory, trial.target, trial.build):
            return UNBUILT
        passed, _seconds = tests_pass(directory, trial.target, trial.build, trial.limit)
        if not passed:
            return KILLED
    return ALIVE


def verdict(directory: Path, trials: list[Trial], mutant: Mutant) -> str:
    target = directory / mutant.path
    original = target.read_text(encoding="utf-8")
    target.write_text(mutant.source, encoding="utf-8")
    try:
        return outcome(directory, trials, mutant.path)
    finally:
        target.write_text(original, encoding="utf-8")


def prepared(directory: Path, targets: list[str]) -> list[Trial] | None:
    trials = list[Trial]()
    for target in targets:
        build = csharp.assemble(directory, target, csharp.LENIENT)
        sound, seconds = tests_pass(directory, target, build, SLOWEST) if build.ok else (False, 0.0)
        if not sound:
            return None
        trials.append(Trial(target, build, max(SHORTEST, round(seconds * 3) + 10)))
    return trials


def examine(context: Context, directory: Path, sources: list[str]) -> Result:
    root = context.root
    before = context.before_ref if gitio.has_ref(root, context.before_ref) else tools.EMPTY_TREE
    after = "HEAD" if context.after == "head" else None
    found = list[Mutant]()
    for path in sources:
        source = read(directory / path)
        if source is not None:
            found.extend(mutants(path, source, changed_lines(root, before, after, path)))
    picked = selected(found, context.config.remote, LIMIT)
    targets = [target for target in csharp.targets(context) if (directory / target).is_file()]
    if not picked or not targets or not all(csharp.build(context, target).ok for target in targets):
        notes = tally(found, len(picked), len(picked), ((UNBUILDABLE, len(picked)),), None)
        return conclude(context, NAME, 0, Findings(sources, found, [], []), notes, FIX)
    trials = prepared(directory, targets)
    if trials is None:
        return Result(NAME, False, 0, (unsound("dotnet-test"),))
    outcomes = [(mutant, verdict(directory, trials, mutant)) for mutant in picked]
    killed = [mutant for mutant, seen in outcomes if seen == KILLED]
    alive = [mutant for mutant, seen in outcomes if seen == ALIVE]
    tried = len(killed) + len(alive)
    notes = tally(found, len(picked), len(picked), ((REFUSED, len(picked) - tried),), None)
    return conclude(context, NAME, tried, Findings(sources, found, killed, alive), notes, FIX)


def run(context: Context) -> Result:
    owned = scope.owned(context.config, context.language or "", context.changed)
    sources = [path for path in owned if is_source(path)]
    if not sources or csharp.missing() is not None:
        return Result(NAME, True, 0)
    with scratch(context.root, "HEAD" if context.after == "head" else None) as directory:
        return Result(NAME, True, 0) if directory is None else examine(context, directory, sources)
