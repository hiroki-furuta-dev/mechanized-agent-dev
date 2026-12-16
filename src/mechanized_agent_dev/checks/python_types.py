import ast
import json
import sys
import tempfile
import tomllib
from importlib import resources
from pathlib import Path

from mechanized_agent_dev import boundary, scope, tools
from mechanized_agent_dev.model import Context, Result

NAME = "types"
ANY_RULE = "reportAny"
PROJECT_FILE = "pyproject.toml"
FIX = (
    "直し方: 上の指摘を1件ずつ直す。型が不明な値(JSON、引数の解析の結果)は、object で受けて isinstance で絞り込む。"
    "Any の値(reportAny)を渡せるのは、「名前: object = 式」と注釈した変数への代入と、"
    "戻り値の型が object の関数の return だけ。"
    "抑止の記法(type: ignore)は働かない。直したら、もう一度 uv run mad check を実行する"
)
Span = tuple[int, int, int, int]


def units(line: str, offset: int) -> int:
    return len(line.encode("utf-8")[:offset].decode("utf-8").encode("utf-16-le")) // 2


def span(node: ast.expr, lines: list[str]) -> Span:
    last = node.end_lineno or node.lineno
    return (
        node.lineno - 1,
        units(lines[node.lineno - 1], node.col_offset),
        last - 1,
        units(lines[last - 1], node.end_col_offset or 0),
    )


def is_object(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Name) and node.id == "object"


def collect(node: ast.AST, returned: ast.expr | None, lines: list[str], found: set[Span]) -> None:
    inside = node.returns if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else returned
    if isinstance(node, ast.AnnAssign) and node.value is not None and is_object(node.annotation):
        found.update((span(node.target, lines), span(node.value, lines)))
    if isinstance(node, ast.Return) and node.value is not None and is_object(inside):
        found.add(span(node.value, lines))
    for child in ast.iter_child_nodes(node):
        collect(child, inside, lines, found)


def sinks(source: str) -> frozenset[Span]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return frozenset()
    found = set[Span]()
    collect(tree, None, source.splitlines(), found)
    return frozenset(found)


def placed(found: dict[str, object]) -> Span | None:
    area = boundary.table(found.get("range")) or {}
    start, end = boundary.table(area.get("start")) or {}, boundary.table(area.get("end")) or {}
    first, left, last, right = start.get("line"), start.get("character"), end.get("line"), end.get("character")
    if isinstance(first, int) and isinstance(left, int) and isinstance(last, int) and isinstance(right, int):
        return (first, left, last, right)
    return None


def received(found: dict[str, object], known: dict[str, frozenset[Span]]) -> bool:
    name = str(found.get("file"))
    if found.get("rule") != ANY_RULE:
        return False
    if name not in known:
        try:
            known[name] = sinks(Path(name).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            known[name] = frozenset()
    return placed(found) in known[name]


def position(found: dict[str, object]) -> str:
    start = boundary.table((boundary.table(found.get("range")) or {}).get("start")) or {}
    line, column = start.get("line"), start.get("character")
    if not isinstance(line, int) or not isinstance(column, int):
        return ""
    return f":{line + 1}:{column + 1}"


def errors(root: Path, report: dict[str, object]) -> list[str]:
    lines: list[str] = []
    known: dict[str, frozenset[Span]] = {}
    for raw in boundary.items(report.get("generalDiagnostics")) or []:
        found = boundary.table(raw) or {}
        if found.get("severity") != "error" or received(found, known):
            continue
        name = str(found.get("file"))
        try:
            name = Path(name).resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
        rule = found.get("rule")
        lines.append(f"{name}{position(found)} - error: {found.get('message')}" + (f" ({rule})" if rule else ""))
    return lines


def declared(root: Path) -> tuple[str, ...]:
    try:
        data = boundary.toml_table((root / PROJECT_FILE).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return ()
    found: object = data
    for key in ("tool", "pytest", "ini_options"):
        found = (boundary.table(found) or {}).get(key)
    return boundary.strings((boundary.table(found) or {}).get("pythonpath")) or ()


def roots(context: Context) -> list[str]:
    places = tuple(
        entry
        for entry, language in scope.assignments(context.config)
        if language == context.language and entry.endswith("/")
    )
    found = (context.root, *(context.root / entry for entry in (*declared(context.root), *places)))
    return list(dict.fromkeys(str(path.resolve()) for path in found if path.is_dir()))


def run(context: Context) -> Result:
    files = tools.owned(context, "*.py")
    if not files:
        return Result(NAME, True, 0)
    packaged = (resources.files("mechanized_agent_dev") / "pyright.json").read_text(encoding="utf-8")
    settings = {**(boundary.table(boundary.json_value(packaged)) or {}), "extraPaths": roots(context)}
    with tempfile.TemporaryDirectory() as directory:
        config = Path(directory) / "pyrightconfig.json"
        config.write_text(json.dumps(settings), encoding="utf-8")
        code, text = tools.output(
            context.root,
            "basedpyright",
            "--outputjson",
            "--project",
            str(config),
            "--pythonpath",
            sys.executable,
            *files,
        )
    try:
        report = boundary.table(boundary.json_value(text)) or {}
    except json.JSONDecodeError:
        report = {}
    analyzed = (boundary.table(report.get("summary")) or {}).get("filesAnalyzed")
    counted = analyzed if isinstance(analyzed, int) and not isinstance(analyzed, bool) else None
    short = tools.shortfall("basedpyright", len(files), counted)
    remaining = errors(context.root, report)
    if code in (0, 1) and not remaining and short is None and counted is not None:
        return Result(NAME, True, counted)
    lines = tools.head(remaining or text.strip().splitlines())
    return Result(NAME, False, counted or 0, (*lines, *(() if short is None else (short,)), FIX))
