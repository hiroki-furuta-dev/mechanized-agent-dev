import json
from pathlib import Path

from mechanized_agent_dev import boundary
from mechanized_agent_dev.model import Context, Result

NAME = "agent-settings"
SETTINGS_FILE = ".claude/settings.json"
LOCAL_FILE = ".claude/settings.local.json"
WINDOW = "autoCompactWindow"
IDLE = "idleCompaction"


def problems(name: str, text: str, threshold: int, local: bool) -> list[str]:
    try:
        data = boundary.table(boundary.json_value(text))
    except json.JSONDecodeError:
        data = None
    if data is None:
        return [f"{name} を JSON の表として読めない"]
    found: list[str] = []
    if data.get("disableAllHooks") is True:
        found.append(
            f"{name} の disableAllHooks が true になっている(編集の前後と終わる前の検査が、どれも呼ばれなくなる)"
        )
    if local and "hooks" in data:
        found.append(f"{name} に hooks がある(手元だけの設定で、検査を呼ぶ hook を足したり換えたりしない)")
    if data.get(IDLE) is not False and (not local or IDLE in data):
        found.append(f"{name} の idleCompaction が false でない(時間の経過での自動の要約が起きる)")
    if data.get("autoCompactEnabled") is False:
        found.append(
            f"{name} の autoCompactEnabled が false になっている(使用量による自動の要約まで切れ、文脈の上限で止まる)"
        )
    window = data.get(WINDOW)
    wrong = not isinstance(window, int) or isinstance(window, bool) or window <= threshold
    if wrong and (not local or WINDOW in data):
        found.append(
            f"{name} の autoCompactWindow が、区切りのしきい値 {threshold} より大きい整数でない"
            "(区切りを求める文より先に、自動の要約が起きる)"
        )
    return found


def read(root: Path, name: str) -> str | None:
    path = root / name
    return path.read_text(encoding="utf-8") if path.is_file() else None


def run(context: Context) -> Result:
    threshold = context.config.handoff_tokens
    texts = [(name, read(context.root, name), name == LOCAL_FILE) for name in (SETTINGS_FILE, LOCAL_FILE)]
    present = [(name, text, local) for name, text, local in texts if text is not None]
    found = [problem for name, text, local in present for problem in problems(name, text, threshold, local)]
    if not found:
        return Result(NAME, True, len(present))
    fix = (
        f'直し方: {SETTINGS_FILE} に "idleCompaction": false と "autoCompactWindow": {threshold + 100000} を書き、'
        f"autoCompactEnabled と disableAllHooks の行は消す。{LOCAL_FILE} からは、上で指摘されたキーを消す"
        "(このファイルは git が無視していても検査が読む)。保護する対象なら、作業を止めて、変えたい中身と理由を報告に書く"
    )
    return Result(NAME, False, len(present), (*found, fix))
