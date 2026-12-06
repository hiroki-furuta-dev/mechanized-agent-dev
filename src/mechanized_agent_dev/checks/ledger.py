import json
import re

from mechanized_agent_dev import boundary
from mechanized_agent_dev.model import Context, Result

NAME = "ledger"
LEDGER_FILE = "ledger/errors.jsonl"
KEYS = frozenset({"date", "kind", "what", "check"})
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
KIND = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
EXAMPLE = '{"date": "2026-01-31", "kind": "empty-test-run", "what": "何が起きたか", "check": null}'


def problem(line: str, check_names: frozenset[str]) -> str | None:
    try:
        entry = boundary.table(boundary.json_value(line))
    except json.JSONDecodeError:
        return "JSON として読めない"
    if entry is None or frozenset(entry) != KEYS:
        return f"キーは {', '.join(sorted(KEYS))} の4つだけにする"
    date, kind, what = entry["date"], entry["kind"], entry["what"]
    if not isinstance(date, str) or not DATE.fullmatch(date):
        return "date は YYYY-MM-DD で書く"
    if not isinstance(kind, str) or not KIND.fullmatch(kind):
        return "kind は英小文字と数字をハイフンでつないで書く(同じ類型には同じ kind を使う)"
    if not isinstance(what, str) or not what.strip():
        return "what に、起きた誤りを1文で書く"
    check = entry["check"]
    if check is not None and check not in check_names:
        return f"check は null か、検査の名前({', '.join(sorted(check_names))})にする"
    return None


def run(context: Context) -> Result:
    path = context.root / LEDGER_FILE
    if not path.is_file():
        return Result(NAME, False, 0, (f"{LEDGER_FILE} が無い。直し方: 空のファイルを作る",))
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    messages = tuple(
        f"{LEDGER_FILE}:{number}: {found}"
        for number, line in enumerate(lines, start=1)
        if (found := problem(line, context.check_names))
    )
    if messages:
        return Result(NAME, False, len(lines), (*messages, f"直し方: 1件を1行の JSON で書く。例: {EXAMPLE}"))
    return Result(NAME, True, len(lines))
