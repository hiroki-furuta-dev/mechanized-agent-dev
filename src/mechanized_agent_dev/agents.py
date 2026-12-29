import json
from collections.abc import Mapping
from dataclasses import dataclass

CLAUDE = "claude"
CODEX = "codex"
ANTIGRAVITY = "antigravity"
KINDS: dict[str, str] = {
    "pre": "編集とコマンドの前の拒否",
    "post": "編集とコマンドの後に、速い検査の結果を返す",
    "stop": "終わる前の検査と差し戻し",
    "failure": "失敗したコマンドに合う教訓を足す",
    "context": "自動の要約の制御",
    "instructions": "指示ファイル",
}
ENTRY_KINDS = frozenset({"pre", "post", "stop"})
HOW_TO_FILL = (
    "直し方: エージェントの一式(Agent)の slots に、機能の種類("
    + "、".join(KINDS)
    + ")を1つずつ書く。作った機能は has(種類, 担うもの)、作れない機能は lacks(種類, 理由) で書く"
)
BROKEN_ENTRY = "検査の入口(uv run mad hook pre)が失敗したので止めた。直し方: 上の操作をやり直さず、この文を人に知らせる"


@dataclass(frozen=True)
class Hook:
    event: str
    timeout: int
    matcher: str | None = None


@dataclass(frozen=True)
class Slot:
    kind: str
    by: str = ""
    hook: Hook | None = None
    limits: str = ""
    absent: str = ""


@dataclass(frozen=True)
class Agent:
    name: str
    slots: tuple[Slot, ...]
    settings_key: str = "hooks"
    bare_handlers: bool = False
    opens_on_error: bool = False

    def reasons(self) -> dict[str, str]:
        return {slot.kind: slot.absent for slot in self.slots if slot.absent}


def has(kind: str, by: str, hook: Hook | None = None, limits: str = "") -> Slot:
    return Slot(kind, by, hook, limits)


def lacks(kind: str, why: str) -> Slot:
    return Slot(kind, absent=why)


def slot_problem(slot: Slot) -> str | None:
    if slot.kind not in KINDS:
        return f"知らない種類: {slot.kind}"
    if slot.absent and (slot.by or slot.hook is not None or slot.limits):
        return f"{slot.kind}: 担うものと「無い」理由の両方がある"
    if not slot.absent.strip() and not slot.by.strip():
        return f"{slot.kind}: 担うものが無いのに、無い理由が書かれていない"
    if slot.kind in ENTRY_KINDS and slot.by and slot.hook is None:
        return f"{slot.kind}: 入口を呼ぶ hook の設定が書かれていない"
    if slot.hook is not None and slot.hook.timeout <= 0:
        return f"{slot.kind}: hook の時間の上限が正の秒数でない"
    return None


def problems(agent: Agent) -> tuple[str, ...]:
    found = [problem for problem in map(slot_problem, agent.slots) if problem is not None]
    kinds = [slot.kind for slot in agent.slots]
    found.extend(f"{kind}: この種類が書かれていない" for kind in KINDS if kind not in kinds)
    found.extend(f"{kind}: この種類が2回書かれている" for kind in KINDS if kinds.count(kind) > 1)
    events = [slot.hook.event for slot in agent.slots if slot.hook is not None]
    found.extend(
        f"{event}: hook のイベントが2回使われている" for event in sorted(set(events)) if events.count(event) > 1
    )
    return tuple(f"{agent.name} の一式の {problem}" for problem in found)


def misnamed(agents: Mapping[str, Agent]) -> tuple[str, ...]:
    return tuple(
        f"{name} として登録した一式の name が {agent.name} になっている"
        for name, agent in agents.items()
        if agent.name != name
    )


def table(agent: Agent) -> tuple[str, ...]:
    by_kind = {slot.kind: slot for slot in agent.slots}
    lines: list[str] = []
    for kind, label in KINDS.items():
        slot = by_kind.get(kind)
        if slot is None:
            lines.append(f"  {label}({kind}): 書かれていない")
        elif slot.absent:
            lines.append(f"  {label}({kind}): 無い({slot.absent})")
        else:
            lines.append(f"  {label}({kind}): {slot.by}" + (f"(制約: {slot.limits})" if slot.limits else ""))
    return tuple(lines)


def command(agent: Agent, kind: str) -> str:
    called = f"uv run mad hook {kind}" + ("" if agent.name == CLAUDE else f" --agent {agent.name}")
    if kind != "pre" or not agent.opens_on_error:
        return called
    refused = json.dumps({"decision": "deny", "reason": BROKEN_ENTRY}, ensure_ascii=False)
    return f"{called} || echo '{refused}'"


def hook_settings(agent: Agent) -> dict[str, object]:
    events: dict[str, object] = {}
    for slot in agent.slots:
        if slot.hook is None:
            continue
        handler = {"type": "command", "command": command(agent, slot.kind), "timeout": slot.hook.timeout}
        if slot.hook.matcher is not None:
            events[slot.hook.event] = [{"matcher": slot.hook.matcher, "hooks": [handler]}]
        else:
            events[slot.hook.event] = [handler] if agent.bare_handlers else [{"hooks": [handler]}]
    return {agent.settings_key: events}


CLAUDE_TOOLS = "Edit|Write|MultiEdit|NotebookEdit|Bash"
CODEX_TOOLS = "^(Bash|apply_patch)$"
ANTIGRAVITY_TOOLS = "run_command|write_file|edit_file"
AGENTS: dict[str, Agent] = {
    CLAUDE: Agent(
        CLAUDE,
        (
            has("pre", "PreToolUse", Hook("PreToolUse", 30, CLAUDE_TOOLS)),
            has("post", "PostToolUse", Hook("PostToolUse", 60, CLAUDE_TOOLS)),
            has("stop", "Stop", Hook("Stop", 600)),
            has("failure", "PostToolUseFailure", Hook("PostToolUseFailure", 30, "Bash")),
            has("context", ".claude/settings.json の autoCompactWindow と idleCompaction"),
            has("instructions", "AGENTS.md", limits="CLAUDE.md があるときは、そこから @AGENTS.md で読ませる"),
        ),
    ),
    CODEX: Agent(
        CODEX,
        (
            has(
                "pre",
                "PreToolUse",
                Hook("PreToolUse", 30, CODEX_TOOLS),
                "Web 検索と、動いているコマンドへの追加の入力(write_stdin)では呼ばれない。"
                "hook は、人が信頼を記録するまで飛ばされ、中身を変えるとまた飛ばされる",
            ),
            has(
                "post",
                "PostToolUse の additionalContext",
                Hook("PostToolUse", 60, CODEX_TOOLS),
                "終了コード 2 で返すと道具の結果が消え、失敗した実行に見えるので使わない",
            ),
            has("stop", "Stop", Hook("Stop", 600)),
            has(
                "failure",
                "PostToolUse(失敗したコマンドの後にも動く)",
                limits="失敗のときだけ動く hook は無いので、成功したコマンドの出力とも照らし合わせる",
            ),
            has(
                "context",
                "config.toml の model_auto_compact_token_limit",
                limits="始まる使用量を変えるだけで、完全に切る設定は見つからない。設定した値は検査で確かめていない",
            ),
            has("instructions", "AGENTS.md", limits="つないだ全体で 32KiB まで(既定)"),
        ),
    ),
    ANTIGRAVITY: Agent(
        ANTIGRAVITY,
        (
            has(
                "pre",
                "PreToolUse",
                Hook("PreToolUse", 30, ANTIGRAVITY_TOOLS),
                "hook が時間切れになると、操作は通る",
            ),
            lacks(
                "post",
                "PostToolUse が返せるのは、道具の結果の全体の置き換え(overwriteResult)だけで、"
                "結果を残したまま検査の結果を足せない。終わる前の検査で代える",
            ),
            has(
                "stop",
                "Stop",
                Hook("Stop", 600),
                "人への知らせ(systemMessage)を返す口が無いので、標準エラーに出す。最後の報告の文は hook に届かない",
            ),
            lacks(
                "failure",
                "失敗のときだけ動く hook が無く、PostToolUse からも、結果を残したまま文を足せない",
            ),
            lacks(
                "context",
                "自動の要約の設定がリポジトリに置くファイルに無い。環境変数 AGY_CLI_AUTO_COMPACT_OVERRIDE で"
                "始まる使用量は変えられるが、起動する人の環境にあるので検査で確かめられない",
            ),
            has("instructions", "AGENTS.md", limits="1ファイル 24,000 バイトまで。作業フォルダより下の階層は読まない"),
        ),
        settings_key="mad",
        bare_handlers=True,
        opens_on_error=True,
    ),
}
