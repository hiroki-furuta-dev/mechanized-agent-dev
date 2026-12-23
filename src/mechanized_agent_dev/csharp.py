import atexit
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from mechanized_agent_dev import tools
from mechanized_agent_dev.model import Context

SUFFIXES = frozenset({".cs"})
PATTERNS = ("*.cs",)
SOLUTIONS = ("*.sln",)
PROJECTS = ("*.csproj",)
ARTIFACTS = "ArtifactsPath"
QUIET = {
    "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
    "DOTNET_NOLOGO": "1",
    "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
    "DOTNET_CLI_USE_MSBUILD_SERVER": "0",
    "MSBUILDDISABLENODEREUSE": "1",
}
STRICT = (
    "-warnaserror",
    "-p:UseSharedCompilation=false",
    "-p:Nullable=enable",
    "-p:EnableNETAnalyzers=true",
    "-p:AnalysisLevel=8.0-all",
    "-p:EnforceCodeStyleInBuild=true",
    "-consoleloggerparameters:NoSummary",
)
LENIENT = (
    "-p:UseSharedCompilation=false",
    "-p:RunAnalyzers=false",
    "-p:TreatWarningsAsErrors=false",
    "-p:WarningsAsErrors=",
    "-p:Nullable=enable",
    "-consoleloggerparameters:NoSummary",
)
DIAGNOSTIC = re.compile(
    r"^\s*(?P<where>.*?)\s*:\s*(?:error|warning)\s+(?P<code>[A-Za-z]+)\d+\s*:\s*(?P<what>.*?)(?:\s+\[[^\]]*\])?$"
)
COMPILER = "CS"
INSTALL = "直し方: .NET の SDK(dotnet 8 以降)を機械に入れ、PATH に通す"
NO_PROJECT = (
    "C# に割り当てた場所に、ソリューション(.sln)もプロジェクト(.csproj)も無い。"
    "直し方: その場所に .csproj を置き、テストのプロジェクトと一緒に .sln にまとめる"
)
built = dict[tuple[Path, str], "Build"]()


@dataclass(frozen=True)
class Build:
    directory: Path
    ok: bool
    lines: tuple[str, ...]


def tool() -> str | None:
    return shutil.which("dotnet")


def missing() -> str | None:
    return None if tool() is not None else f"道具が見つからない: dotnet。{INSTALL}"


def topmost(names: tuple[str, ...]) -> tuple[str, ...]:
    homes = {str(PurePosixPath(name).parent): name for name in sorted(names, reverse=True)}
    return tuple(
        sorted(
            name
            for home, name in homes.items()
            if not any(str(parent) in homes for parent in PurePosixPath(home).parents)
        )
    )


def chosen(solutions: tuple[str, ...], projects: tuple[str, ...]) -> tuple[str, ...]:
    return topmost(solutions or projects)


def targets(context: Context) -> tuple[str, ...]:
    return chosen(tools.owned(context, *SOLUTIONS), tools.owned(context, *PROJECTS))


def run(arguments: list[str], cwd: Path, artifacts: Path, timeout: float | None = None) -> tuple[int, tuple[str, ...]]:
    env = {**os.environ, **QUIET, ARTIFACTS: str(artifacts)}
    code, text = tools.watched(arguments, cwd, env, timeout)
    return code, tuple(text.strip().splitlines())


def whitespace(root: Path, target: str, verify: bool) -> tuple[int, tuple[str, ...]]:
    check = ("--verify-no-changes",) if verify else ()
    with tempfile.TemporaryDirectory(prefix="mad-csharp-") as directory:
        return run([str(tool()), "format", "whitespace", target, "--no-restore", *check], root, Path(directory))


def assemble(root: Path, target: str, options: tuple[str, ...] = STRICT) -> Build:
    directory = Path(tempfile.mkdtemp(prefix="mad-csharp-"))
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    code, lines = run([str(tool()), "build", target, *options], root, directory)
    return Build(directory, code == 0, tuple(dict.fromkeys(lines)))


def build(context: Context, target: str) -> Build:
    key = (context.root, target)
    if key not in built:
        built[key] = assemble(context.root, target)
    return built[key]


def diagnostics(lines: tuple[str, ...], compiler: bool) -> tuple[str, ...]:
    found = dict[str, None]()
    for line in lines:
        match = DIAGNOSTIC.match(line)
        if match is not None and (match.group("code") == COMPILER) is compiler:
            found[" ".join(line.split())] = None
    return tuple(found)
