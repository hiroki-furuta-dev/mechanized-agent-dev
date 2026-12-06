from pathlib import PurePosixPath

from mechanized_agent_dev.model import Context, Result

NAME = "notes"
SUFFIXES = frozenset({".md", ".txt", ".rst", ".log", ".tmp", ".bak", ".orig"})
PLACES = ("docs/", "lessons/", "plugin/", ".github/", ".claude/", "ledger/examples/")
FILES = frozenset({"README.md", "AGENTS.md", "CLAUDE.md", "LICENSE", "LICENSE.md", "LICENSE.txt", "NOTICE"})
FIX = (
    "直し方: 作業の途中のメモは残さない。制約はテスト・型・lint にする。採らなかった案と理由は docs/adr/ の決定の記録に書く。"
    "失敗からの回復の手順は lessons/ に書く。どれでもなければ消す(経緯はコミットの文に書く)"
)


def is_stray(path: str) -> bool:
    parts = PurePosixPath(path)
    if parts.suffix not in SUFFIXES or path in FILES or path.startswith(PLACES):
        return False
    return not parts.name.startswith("requirements")


def run(context: Context) -> Result:
    stray = tuple(path for path in context.changed if is_stray(path) and (context.root / path).exists())
    if not stray:
        return Result(NAME, True, len(context.changed))
    messages = tuple(f"決まった置き場の外に文書がある: {path}" for path in stray)
    return Result(NAME, False, len(context.changed), (*messages, FIX))
