import ast
import copy
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from mechanized_agent_dev import gitio, project, tools
from mechanized_agent_dev.checks.mutation_tally import LATE, Findings, Mutant, conclude, share, tally
from mechanized_agent_dev.checks.python_test_strength import is_test_file
from mechanized_agent_dev.checks.python_tests import DURATION
from mechanized_agent_dev.checks.python_tests import seconds as test_seconds
from mechanized_agent_dev.checks.python_tests import spent as test_spent
from mechanized_agent_dev.model import Context, Remote, Result

NAME = "mutation"
LIMIT = 20
SHORTEST = 60.0
SLOWEST = 900.0
NO_TESTS = 5
LIGHT_SHARE = 0.01
TAIL = 15
TIMED_OUT = "テストが時間の上限までに終わらなかった"
KILLED = "killed"
ALIVE = "alive"
UNKNOWN = "unknown"
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
SUMMARY = "short test summary info"
OUTCOME = re.compile(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", re.MULTILINE)
SKIPPED_NAMES = frozenset({"conftest.py"})
COMPARISONS: dict[type[ast.cmpop], tuple[type[ast.cmpop], str]] = {
    ast.Eq: (ast.NotEq, "== を != に変えた"),
    ast.NotEq: (ast.Eq, "!= を == に変えた"),
    ast.Lt: (ast.GtE, "< を >= に変えた"),
    ast.GtE: (ast.Lt, ">= を < に変えた"),
    ast.Gt: (ast.LtE, "> を <= に変えた"),
    ast.LtE: (ast.Gt, "<= を > に変えた"),
    ast.Is: (ast.IsNot, "is を is not に変えた"),
    ast.IsNot: (ast.Is, "is not を is に変えた"),
    ast.In: (ast.NotIn, "in を not in に変えた"),
    ast.NotIn: (ast.In, "not in を in に変えた"),
}
ARITHMETIC: dict[type[ast.operator], tuple[type[ast.operator], str]] = {
    ast.Add: (ast.Sub, "+ を - に変えた"),
    ast.Sub: (ast.Add, "- を + に変えた"),
    ast.Mult: (ast.Add, "* を + に変えた"),
}
FIX = (
    "直し方: 示された行を、示されたとおりに変えると落ちるテストを足す(その行の振る舞いを確かめるテスト)。"
    "振る舞いを持たない行なら、その行を消す。"
    f"この検査は、変更した関数の中の行を、1行に1か所、1回に多くて {LIMIT} か所、1か所ずつ変えてテストを実行する"
    "(テストが速く終わる場所から試し、テストの検査にかかった時間を過ぎたら、残りの場所は試さない。"
    "関係するテストのうち短く終わるファイルを先に実行し、その時間は数えない)"
)
UNSOUND = (
    "コードを変える前から、ファイルの写しの上でテストが落ちるので、テストが変更を見つけるかを確かめられない"
    "(上は、変える前のコードでの実行の出力の終わり)。"
    "直し方: pytest の検査が落ちているなら、先にそれを直す。"
    "pytest の検査が通っているなら、テストが、実行する場所で変わるもの"
    "(git の管理の外のファイル、.git、環境変数、道具の警告の文)に頼らないようにする"
)


def constant(node: ast.Constant) -> str | None:
    value = node.value
    if isinstance(value, bool):
        node.value = not value
        return f"{value} を {not value} に変えた"
    if isinstance(value, int):
        node.value = value + 1
        return f"{value} を {value + 1} に変えた"
    return None


def mutate(node: ast.AST) -> str | None:
    if isinstance(node, ast.Return):
        if node.value is None:
            return None
        node.value = ast.Constant(None)
        return "戻り値を None に変えた"
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        node.value = ast.Constant(None)
        return "呼び出しの文を消した"
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARISONS:
        swapped, what = COMPARISONS[type(node.ops[0])]
        node.ops = [swapped()]
        return what
    if isinstance(node, ast.BoolOp):
        both = isinstance(node.op, ast.And)
        node.op = ast.Or() if both else ast.And()
        return "and を or に変えた" if both else "or を and に変えた"
    if isinstance(node, ast.If | ast.While | ast.IfExp) and not isinstance(node.test, ast.Compare | ast.BoolOp):
        node.test = ast.UnaryOp(ast.Not(), node.test)
        return "条件を逆にした"
    if isinstance(node, ast.BinOp | ast.AugAssign) and type(node.op) in ARITHMETIC:
        replaced, what = ARITHMETIC[type(node.op)]
        node.op = replaced()
        return what
    if isinstance(node, ast.Constant):
        return constant(node)
    return None


def targets(tree: ast.Module, lines: frozenset[int] | None) -> list[tuple[int, int]]:
    order = list(ast.walk(tree))
    inside = {
        id(node)
        for function in order
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        for statement in function.body
        for node in ast.walk(statement)
    }
    return [
        (index, node.lineno)
        for index, node in enumerate(order)
        if id(node) in inside and isinstance(node, ast.stmt | ast.expr) and (lines is None or node.lineno in lines)
    ]


def mutants(path: str, source: str, lines: frozenset[int] | None) -> list[Mutant]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    plain = ast.unparse(tree)
    found = list[Mutant]()
    for index, line in targets(tree, lines):
        clone = copy.deepcopy(tree)
        what = mutate(list(ast.walk(clone))[index])
        if what is None:
            continue
        text = ast.unparse(ast.fix_missing_locations(clone))
        if text != plain:
            found.append(Mutant(path, line, what, text + "\n"))
    return sorted(found, key=lambda mutant: mutant.line)


def chosen(found: list[Mutant], limit: int) -> list[Mutant]:
    places: dict[tuple[str, int], Mutant] = {}
    for mutant in sorted(found, key=lambda mutant: mutant.path):
        places[mutant.path, mutant.line] = mutant
    picked = list(places.values())
    if len(picked) <= limit:
        return picked
    step = (len(picked) - 1) / (limit - 1)
    return [picked[index] for index in dict.fromkeys(round(number * step) for number in range(limit))]


def selected(found: list[Mutant], remotes: tuple[Remote, ...], limit: int) -> list[Mutant]:
    names = {path: remote.name for remote in remotes if remote.mutation_verify for path in remote.mutation}
    groups = dict[str | None, list[Mutant]]()
    for mutant in found:
        groups.setdefault(names.get(mutant.path), []).append(mutant)
    return [mutant for group in groups.values() for mutant in chosen(group, limit)]


def changed_lines(root: Path, before: str, after: str | None, path: str) -> frozenset[int] | None:
    if gitio.show(root, f"{before}:{path}") is None:
        return None
    text = gitio.line_diff(root, before, after, path)
    return frozenset(
        line
        for hunk in HUNK.finditer(text)
        for line in range(int(hunk.group(1)), int(hunk.group(1)) + int(hunk.group(2) or 1))
    )


@contextmanager
def scratch(root: Path, after: str | None) -> Generator[Path | None]:
    if after is not None:
        with tools.extracted(root, after) as directory:
            yield directory
        return
    with tempfile.TemporaryDirectory() as name:
        for relative in tools.files(root):
            target = Path(name) / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(root / relative, target)
        yield Path(name)


def test_files(directory: Path) -> list[str]:
    names = sorted(path.relative_to(directory).as_posix() for path in directory.rglob("*.py"))
    return [
        name
        for name in names
        if is_test_file(name)
        and PurePosixPath(name).name.startswith("test_")
        and not name.startswith((".", tools.EXAMPLES))
    ]


def related(directory: Path, tests: list[str], path: str) -> list[str]:
    parts = PurePosixPath(path)
    stem = parts.parent.name if parts.stem == "__init__" else parts.stem
    word = re.compile(rf"\b{re.escape(stem)}\b")
    return [name for name in tests if word.search((directory / name).read_text(encoding="utf-8"))] if stem else []


def failed_tests(output: str) -> tuple[str, ...]:
    _, found, summary = output.rpartition(SUMMARY)
    return tuple(dict.fromkeys(OUTCOME.findall(summary))) if found else ()


def test_run(directory: Path, timeout: float, *selected: str) -> tuple[bool, tuple[str, ...], tuple[str, ...]]:
    try:
        proc = tools.pytest(directory, "-x", *selected, source=directory / tools.SOURCE_DIRECTORY, timeout=timeout)
    except subprocess.TimeoutExpired:
        return True, (TIMED_OUT,), ()
    lines = tuple(DURATION.sub("", line) for line in (proc.stdout + proc.stderr).strip().splitlines()[-TAIL:])
    return proc.returncode not in (0, NO_TESTS), lines, failed_tests(proc.stdout)


@dataclass
class Trial:
    directory: Path
    timeout: float
    unchanged: dict[tuple[str, ...], bool] = field(default_factory=dict[tuple[str, ...], bool])
    trouble: tuple[str, ...] = ()
    light_seconds: float = 0.0

    def passes_unchanged(self, selected: tuple[str, ...]) -> bool:
        if selected not in self.unchanged:
            failed, lines, _ = test_run(self.directory, self.timeout, *selected)
            self.unchanged[selected] = not failed
            if failed:
                self.trouble = lines
        return self.unchanged[selected]

    def fails_with(self, mutant: Mutant, selected: tuple[str, ...]) -> tuple[str, ...] | None:
        target = self.directory / mutant.path
        original = target.read_text(encoding="utf-8")
        target.write_text(mutant.source, encoding="utf-8")
        try:
            failed, _, tests = test_run(self.directory, self.timeout, *selected)
        finally:
            target.write_text(original, encoding="utf-8")
        return tests if failed else None

    def caught(self, mutant: Mutant, selected: tuple[str, ...]) -> bool | None:
        tests = self.fails_with(mutant, selected)
        if tests is None:
            return None
        if tests and self.passes_unchanged(tests):
            return True
        return self.passes_unchanged(selected)

    def caught_early(self, mutant: Mutant, light: tuple[str, ...]) -> bool:
        started = time.monotonic()
        try:
            return self.caught(mutant, light) is True
        finally:
            self.light_seconds += time.monotonic() - started

    def uncounted(self, limit: float) -> float:
        return min(self.light_seconds, limit)

    def verdict(self, mutant: Mutant, near: tuple[str, ...], light: tuple[str, ...] = ()) -> str:
        if light and self.caught_early(mutant, light):
            return KILLED
        if near and self.caught(mutant, near):
            return KILLED
        caught = self.caught(mutant, ())
        if caught is None:
            return ALIVE
        return KILLED if caught else UNKNOWN


def survivors(
    picked: list[Mutant], limit: float, verdict: Callable[[Mutant], str], clock: Callable[[], float]
) -> tuple[int, list[Mutant] | None]:
    started = clock()
    alive = list[Mutant]()
    tried = 0
    for mutant in picked:
        if tried and clock() - started > limit:
            break
        tried += 1
        found = verdict(mutant)
        if found == UNKNOWN:
            return tried, None
        if found == ALIVE:
            alive.append(mutant)
    return tried, alive


def near(directory: Path, tests: list[str], path: str) -> tuple[str, ...]:
    found = related(directory, tests, path)
    return () if len(found) == len(tests) else tuple(found)


def cost(selected: tuple[str, ...], spent: dict[str, float]) -> float:
    if not selected:
        return sum(spent.values())
    modules = tuple(name.removesuffix(".py").replace("/", ".") for name in selected)
    return sum(
        taken
        for name, taken in spent.items()
        if any(name == module or name.startswith(f"{module}.") for module in modules)
    )


def lightest(tests: list[str], spent: dict[str, float]) -> tuple[str, ...]:
    allowed = cost(tuple(tests), spent) * LIGHT_SHARE
    found = list[str]()
    for name in sorted(tests, key=lambda test: cost((test,), spent)):
        if cost((*found, name), spent) > allowed:
            break
        found.append(name)
    return tuple(found) if len(found) < len(tests) else ()


def cheapest_first(picked: list[Mutant], nearby: dict[str, tuple[str, ...]], spent: dict[str, float]) -> list[Mutant]:
    return sorted(picked, key=lambda mutant: cost(nearby[mutant.path], spent))


def patience(test_runs: list[float]) -> float:
    return max(SHORTEST, test_runs[-1] * 3 + 30) if test_runs else SLOWEST


def budget(test_runs: list[float]) -> float:
    return max(SHORTEST, test_runs[-1]) if test_runs else SLOWEST


def is_source(path: str) -> bool:
    return (
        path.endswith(".py")
        and not is_test_file(path)
        and not path.startswith((tools.EXAMPLES, project.DIRECTORY))
        and PurePosixPath(path).name not in SKIPPED_NAMES
    )


def run(context: Context) -> Result:
    root = context.root
    sources = [path for path in context.changed if is_source(path)]
    if not sources:
        return Result(NAME, True, 0)
    before = context.before_ref if gitio.has_ref(root, context.before_ref) else tools.EMPTY_TREE
    after = "HEAD" if context.after == "head" else None
    with scratch(root, after) as directory:
        if directory is None:
            return Result(NAME, True, 0)
        found = list[Mutant]()
        for path in sources:
            target = directory / path
            if target.is_file():
                lines = changed_lines(root, before, after, path)
                found.extend(mutants(path, target.read_text(encoding="utf-8"), lines))
        kept = selected(found, context.config.remote, LIMIT)
        picked = share(kept, context.config.remote, context.part)
        tests = test_files(directory)
        trial = Trial(directory, patience(test_seconds))
        nearby = {path: near(directory, tests, path) for path in {mutant.path for mutant in picked}}
        light = {path: lightest(related(directory, tests, path), test_spent) for path in nearby}

        def verdict(mutant: Mutant) -> str:
            return trial.verdict(mutant, nearby[mutant.path], light[mutant.path])

        limit = budget(test_seconds)

        def clock() -> float:
            return time.monotonic() - trial.uncounted(limit)

        ordered = cheapest_first(picked, nearby, test_spent)
        tried, alive = survivors(ordered, limit, verdict, clock)
    if alive is None:
        return Result(NAME, False, tried, (*trial.trouble, UNSOUND))
    notes = tally(found, len(kept), len(picked), ((LATE, len(picked) - tried),), context.part)
    elsewhere = {mutant.path for mutant in kept} - {mutant.path for mutant in picked}
    here = [path for path in sources if path not in elsewhere]
    killed = [mutant for mutant in ordered[:tried] if mutant not in alive]
    return conclude(context, NAME, tried, Findings(here, found, killed, alive), notes, FIX)
