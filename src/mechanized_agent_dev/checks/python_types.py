import json
import sys
import tempfile
from importlib import resources
from pathlib import Path

from mechanized_agent_dev import boundary, tools
from mechanized_agent_dev.model import Context, Result

NAME = "types"
FIX = (
    "直し方: 上の指摘を1件ずつ直す。型が不明な値(JSON、引数の解析の結果)は、object で受けて isinstance で絞り込む。"
    "抑止の記法(type: ignore)は働かない。直したら、もう一度 uv run mad check を実行する"
)


def position(found: dict[str, object]) -> str:
    start = boundary.table((boundary.table(found.get("range")) or {}).get("start")) or {}
    line, column = start.get("line"), start.get("character")
    if not isinstance(line, int) or not isinstance(column, int):
        return ""
    return f":{line + 1}:{column + 1}"


def errors(root: Path, report: dict[str, object]) -> list[str]:
    lines: list[str] = []
    for raw in boundary.items(report.get("generalDiagnostics")) or []:
        found = boundary.table(raw) or {}
        if found.get("severity") != "error":
            continue
        name = str(found.get("file"))
        try:
            name = Path(name).resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
        rule = found.get("rule")
        lines.append(f"{name}{position(found)} - error: {found.get('message')}" + (f" ({rule})" if rule else ""))
    return lines


def run(context: Context) -> Result:
    files = tools.python_files(context.root)
    if not files:
        return Result(NAME, True, 0)
    packaged = (resources.files("mechanized_agent_dev") / "pyright.json").read_text(encoding="utf-8")
    settings = {**(boundary.table(boundary.json_value(packaged)) or {}), "extraPaths": [str(context.root)]}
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
    if code == 0 and short is None and counted is not None:
        return Result(NAME, True, counted)
    lines = tools.head(errors(context.root, report) or text.strip().splitlines())
    return Result(NAME, False, counted or 0, (*lines, *(() if short is None else (short,)), FIX))
