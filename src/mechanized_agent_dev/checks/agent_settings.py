import json

from mechanized_agent_dev import boundary
from mechanized_agent_dev.model import Context, Result

NAME = "agent-settings"
SETTINGS_FILE = ".claude/settings.json"


def problems(text: str, threshold: int) -> list[str]:
    try:
        data = boundary.table(boundary.json_value(text))
    except json.JSONDecodeError:
        data = None
    if data is None:
        return [f"{SETTINGS_FILE} を JSON の表として読めない"]
    found: list[str] = []
    if data.get("idleCompaction") is not False:
        found.append("idleCompaction が false でない(時間の経過での自動の要約が起きる)")
    if data.get("autoCompactEnabled") is False:
        found.append("autoCompactEnabled が false になっている(使用量による自動の要約まで切れ、文脈の上限で止まる)")
    window = data.get("autoCompactWindow")
    if not isinstance(window, int) or isinstance(window, bool) or window <= threshold:
        found.append(
            f"autoCompactWindow が、区切りのしきい値 {threshold} より大きい整数でない"
            "(区切りを求める文より先に、自動の要約が起きる)"
        )
    return found


def run(context: Context) -> Result:
    path = context.root / SETTINGS_FILE
    if not path.is_file():
        return Result(NAME, True, 0)
    threshold = context.config.handoff_tokens
    found = problems(path.read_text(encoding="utf-8"), threshold)
    if not found:
        return Result(NAME, True, 1)
    fix = (
        f'直し方: {SETTINGS_FILE} に "idleCompaction": false と "autoCompactWindow": {threshold + 100000} を書き、'
        "autoCompactEnabled の行は消す。このファイルが保護する対象なら、作業を止めて、変えたい中身と理由を報告に書く"
    )
    return Result(NAME, False, 1, (*found, fix))
