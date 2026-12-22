import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path, PurePosixPath

from mechanized_agent_dev import csharp, tools
from mechanized_agent_dev.model import Context, Result

FORMAT_NAME = "dotnet-format"
LINT_NAME = "csharp-analyzers"
TYPES_NAME = "csharp-build"
TESTS_NAME = "dotnet-test"
FORMAT_FIX = "直し方: uv run mad format を実行する(書式だけを直す。意味は変えない)"
LINT_FIX = (
    "直し方: 上の解析器の指摘(CA…、IDE… など)を1件ずつ直す。"
    "黙らせる記法(#pragma warning、SuppressMessage)はコメントの検査が止める。直したら、もう一度 uv run mad check を実行する"
)
TYPES_FIX = (
    "直し方: 上のコンパイラの指摘(CS…)を1件ずつ直す。警告はエラーとして扱い、null の検査(Nullable)は有効にしてある。"
    "null になりうる値は、型に ? を付けるか、使う前に確かめる。! で黙らせない"
)
OUTSIDE_FIX = (
    "直し方: そのソースを、プロジェクト(.csproj)のあるフォルダの下へ移す。要らないソースなら消す。"
    "どのプロジェクトにも入っていないソースは、コンパイルも解析もされない"
)
UNREADABLE = "ビルドが失敗したが、指摘を読めなかった。直し方: 下の出力を読み、プロジェクトの設定か依存の取得を直す"
NOT_BUILT = "ビルドが通っていないので、テストを実行できなかった(csharp-build と csharp-analyzers の指摘を先に直す)"
TESTS_FIX = "直し方: 上の失敗を直してから、もう一度 uv run mad check を実行する"
NO_TESTS = (
    "合格したテストが0件だった。直し方: テストのプロジェクトを作ってソリューションに入れ、"
    "少なくとも1件が実行されて合格するようにする。skip したテストは合格に数えない"
)
RESULTS = "{http://microsoft.com/schemas/VisualStudio/TeamTest/2010}Counters"


def located(context: Context, name: str) -> tuple[tuple[str, ...], Result | None]:
    absent = csharp.missing()
    if absent is not None:
        return (), Result(name, False, 0, (absent,))
    found = csharp.targets(context)
    return found, None if found else Result(name, False, 0, (csharp.NO_PROJECT,))


def prepared(context: Context, name: str) -> tuple[list[csharp.Build], Result | None]:
    found, stopped = located(context, name)
    return [csharp.build(context, target) for target in found], stopped


def outside(context: Context, files: tuple[str, ...]) -> tuple[str, ...]:
    homes = {str(PurePosixPath(name).parent) for name in tools.owned(context, *csharp.PROJECTS)}
    return tuple(name for name in files if not any(str(parent) in homes for parent in PurePosixPath(name).parents))


def judged(context: Context, name: str, compiler: bool, fix: str) -> Result:
    files = tools.owned(context, *csharp.PATTERNS)
    if not files:
        return Result(name, True, 0)
    builds, stopped = prepared(context, name)
    if stopped is not None:
        return stopped
    found = tuple(line for build in builds for line in csharp.diagnostics(build.lines, compiler))
    if found:
        return Result(name, False, 0, (*tools.head(list(found)), fix))
    silent = [build for build in builds if not build.ok and not csharp.diagnostics(build.lines, not compiler)]
    if silent:
        return Result(name, False, 0, (UNREADABLE, *tools.head([line for build in silent for line in build.lines])))
    stray = outside(context, files) if compiler else ()
    if stray:
        messages = tuple(f"{path}: どのプロジェクトにも入っていない" for path in stray)
        return Result(name, False, len(files) - len(stray), (*messages, OUTSIDE_FIX))
    return Result(name, True, len(files))


def run_types(context: Context) -> Result:
    return judged(context, TYPES_NAME, True, TYPES_FIX)


def run_lint(context: Context) -> Result:
    return judged(context, LINT_NAME, False, LINT_FIX)


def run_format(context: Context) -> Result:
    files = tools.owned(context, *csharp.PATTERNS)
    if not files:
        return Result(FORMAT_NAME, True, 0)
    found, stopped = located(context, FORMAT_NAME)
    if stopped is not None:
        return stopped
    messages = list[str]()
    for target in found:
        code, lines = csharp.whitespace(context.root, target, True)
        messages.extend(lines if code != 0 else ())
    if messages:
        return Result(FORMAT_NAME, False, len(files), (*tools.head(messages), FORMAT_FIX))
    return Result(FORMAT_NAME, True, len(files))


def passed_count(directory: Path) -> int | None:
    reports = sorted(directory.glob("*.trx"))
    total = 0
    for report in reports:
        try:
            counters = ElementTree.parse(report).find(f".//{RESULTS}")
        except ElementTree.ParseError:
            return None
        total += int(counters.get("passed", "0")) if counters is not None else 0
    return total if reports else None


def run_tests(context: Context) -> Result:
    builds, stopped = prepared(context, TESTS_NAME)
    if stopped is not None:
        return stopped
    passed, messages = 0, list[str]()
    if not all(build.ok for build in builds):
        return Result(TESTS_NAME, False, 0, (NOT_BUILT, TESTS_FIX))
    for target in csharp.targets(context):
        build = csharp.build(context, target)
        with tempfile.TemporaryDirectory() as directory:
            code, lines = csharp.run(
                [str(csharp.tool()), "test", target, "--no-build", "--logger", "trx", "--results-directory", directory],
                context.root,
                build.directory,
            )
            counted = passed_count(Path(directory))
        passed += counted or 0
        messages.extend(tools.head(list(lines)) if code != 0 else ())
    if messages:
        return Result(TESTS_NAME, False, passed, (*messages, TESTS_FIX))
    if passed == 0:
        return Result(TESTS_NAME, False, 0, (NO_TESTS,))
    return Result(TESTS_NAME, True, passed)
