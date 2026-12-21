import atexit
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePosixPath

from mechanized_agent_dev import boundary, tools
from mechanized_agent_dev.model import Context

SOURCES = frozenset({".cpp", ".cc", ".cxx"})
HEADERS = frozenset({".hpp", ".hh", ".hxx", ".h"})
SUFFIXES = SOURCES | HEADERS
PATTERNS = tuple(f"*{suffix}" for suffix in sorted(SUFFIXES))
PROJECT = "CMakeLists.txt"
COMMANDS = "compile_commands.json"
INSTALL = (
    "直し方: uv add --dev 'mechanized-agent-dev[cpp]' で C++ の道具(clang-format、clang-tidy、cmake、ninja)を入れる。"
    "コンパイラ(g++ か clang++)は機械に入れておく"
)
NO_PROJECT = (
    f"C++ に割り当てた場所に {PROJECT} が無い。直し方: その場所の一番上に {PROJECT} を置き、"
    "ソースとテスト(add_test)を登録する"
)
built = dict[tuple[Path, str], "Build"]()


@dataclass(frozen=True)
class Build:
    directory: Path
    ok: bool
    lines: tuple[str, ...]


def tool(name: str) -> str | None:
    beside = Path(sys.executable).parent / name
    return str(beside) if beside.is_file() else shutil.which(name)


def missing(*names: str) -> str | None:
    absent = [name for name in names if tool(name) is None]
    return f"道具が見つからない: {', '.join(absent)}。{INSTALL}" if absent else None


def setting(name: str) -> str:
    return str(resources.files("mechanized_agent_dev") / name)


def projects(context: Context) -> tuple[str, ...]:
    found = tools.owned(context, PROJECT, f"*/{PROJECT}")
    homes = {str(PurePosixPath(name).parent) for name in found}
    return tuple(
        sorted(home for home in homes if not any(str(parent) in homes for parent in PurePosixPath(home).parents))
    )


def run(arguments: list[str], cwd: Path) -> tuple[int, tuple[str, ...]]:
    proc = subprocess.run(arguments, cwd=cwd, capture_output=True, text=True, check=False)
    return proc.returncode, tools.head((proc.stdout + proc.stderr).strip().splitlines())


def assemble(source: Path) -> Build:
    cmake, ninja = tool("cmake"), tool("ninja")
    directory = Path(tempfile.mkdtemp(prefix="mad-cpp-"))
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    code, lines = run(
        [
            str(cmake),
            "-S",
            str(source),
            "-B",
            str(directory),
            "-G",
            "Ninja",
            f"-DCMAKE_MAKE_PROGRAM={ninja}",
            "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
            "-DCMAKE_COMPILE_WARNING_AS_ERROR=ON",
            "-DCMAKE_CXX_SCAN_FOR_MODULES=OFF",
            f"-DCMAKE_PROJECT_INCLUDE={setting('warnings.cmake')}",
        ],
        source,
    )
    if code == 0:
        code, lines = run([str(cmake), "--build", str(directory)], source)
    return Build(directory, code == 0, lines)


def build(context: Context, home: str) -> Build:
    key = (context.root, home)
    if key not in built:
        built[key] = assemble(context.root / home)
    return built[key]


def entry_path(entry: object) -> Path | None:
    found = boundary.table(entry) or {}
    directory, file = found.get("directory"), found.get("file")
    if not isinstance(directory, str) or not isinstance(file, str):
        return None
    return (Path(directory) / file).resolve()


def compiled(directory: Path) -> frozenset[Path]:
    try:
        entries = boundary.items(boundary.json_value((directory / COMMANDS).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return frozenset()
    return frozenset(path for path in map(entry_path, entries or []) if path is not None)
