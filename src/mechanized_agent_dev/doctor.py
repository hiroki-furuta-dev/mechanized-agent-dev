import io
import json
import os
import re
from collections.abc import Iterator, Sequence
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import agents, antigravity, boundary, checks, config, gitio, hooks, init, scaffold, stop
from mechanized_agent_dev.checks import agent_settings, ledger, protected
from mechanized_agent_dev.model import Config, ConfigError

OK = "ok"
BAD = "NG"
NOTE = "注意"
ABSENT = "未導入"
ENTRY = "mad check --staged"
CONFIG_ENTRY = re.compile(r"^\s*(?:-\s+)?entry:(.*)$", re.MULTILINE)
RUNNER = "hook-impl"
FILES = {agents.CODEX: ".codex/hooks.json", agents.ANTIGRAVITY: ".agents/hooks.json"}
INSTALL = "直し方: uv run prek install を実行する(clone のたびに要る)"
PLACE = "直し方: uv run mad init を実行して置く"
BY_PERSON = "保護する対象なので、人が行う"
PLUGIN_FIX = (
    f"直し方: claude plugin marketplace add {scaffold.REPOSITORY} --scope project と "
    f"claude plugin install {scaffold.PLUGIN} --scope project を実行する({BY_PERSON})。"
    f"入れてあるのに {agent_settings.LOCAL_FILE} の {init.ENABLED} で切っているなら、その行を消す"
)
TRUST = (
    "Codex は、人が信頼するまで hook を黙って飛ばす。信頼したかは、この点検では分からない。"
    "hook を置いた後と、中身を変えた後に、Codex の /hooks で信頼する"
)
DRY_RUN_FIX = (
    f"直し方: {config.CONFIG_FILE} を読めるなら、uv sync で検査の道具を入れ直して、もう一度点検する。"
    "それでも拒否が返らないなら、エージェントに作業をさせずに、この文を人に知らせる"
)


@dataclass(frozen=True)
class Item:
    name: str
    status: str
    message: str
    fix: str = ""


def judged(name: str, ok: bool, good: str, bad: str, fix: str) -> Item:
    return Item(name, OK, good) if ok else Item(name, BAD, bad, fix)


def read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def table(path: Path) -> dict[str, object] | None:
    text = read(path)
    return None if text is None else init.settings_table(text)


def settings(root: Path) -> tuple[Config | None, Item]:
    try:
        loaded = config.load(root)
        checks.selected(loaded, root=root)
    except ConfigError as error:
        return None, Item("config", BAD, f"{config.CONFIG_FILE} の [tool.mad] を使えない", str(error))
    return loaded, Item("config", OK, f"{config.CONFIG_FILE} の [tool.mad] を読めた")


def commit_config(root: Path) -> Item:
    name = scaffold.HOOK_CONFIG_FILE
    entries = [str(found[1]).partition(" #")[0] for found in CONFIG_ENTRY.finditer(read(root / name) or "")]
    return judged(
        "commit-config",
        any(ENTRY in entry for entry in entries),
        f"{name} が {ENTRY} を呼ぶ",
        f"{name} が無いか、{ENTRY} を呼ぶ entry が無い",
        f"直し方: uv run mad init --update を実行して、雛形の中身に置き換える({BY_PERSON})",
    )


def commit_hook(root: Path) -> Item:
    path = gitio.hook_file(root, "pre-commit")
    lines = [line for line in (read(path) or "").splitlines() if not line.lstrip().startswith("#")]
    calls = any(ENTRY in line or RUNNER in line for line in lines)
    return judged(
        "commit-hook",
        calls and os.access(path, os.X_OK),
        f"commit の前の検査が git に入っている: {path}",
        f"commit の前の検査が git に入っていない(hook のファイルが無いか、実行できないか、検査を呼ばない): {path}",
        INSTALL,
    )


def placed(name: str, root: Path, relative: str) -> Item:
    return judged(name, (root / relative).is_file(), f"{relative} がある", f"{relative} が無い", PLACE)


def handlers(group: dict[str, object]) -> list[dict[str, object]]:
    inner = boundary.items(group.get("hooks"))
    return [group] if inner is None else [boundary.table(handler) or {} for handler in inner]


def covers(matcher: object, wanted: str | None) -> bool:
    return matcher in (None, "", "*") or matcher == wanted


def called(agent: agents.Agent, slot: agents.Slot) -> str:
    return agents.command(agent, slot.kind).partition(" || ")[0].removeprefix("uv run ")


def silent(agent: agents.Agent, data: dict[str, object] | None) -> list[str]:
    events = boundary.table((data or {}).get(agent.settings_key)) or {}
    found = list[str]()
    for slot in agent.slots:
        if slot.hook is None:
            continue
        groups = [boundary.table(group) or {} for group in boundary.items(events.get(slot.hook.event)) or []]
        commands = [
            str(handler.get("command"))
            for group in groups
            if covers(group.get("matcher"), slot.hook.matcher)
            for handler in handlers(group)
        ]
        if not any(called(agent, slot) in command for command in commands):
            found.append(slot.hook.event)
    return found


def plugin_on(root: Path) -> bool:
    shared, local = (
        (boundary.table((table(root / name) or {}).get(init.ENABLED)) or {}).get(scaffold.PLUGIN)
        for name in (agent_settings.SETTINGS_FILE, agent_settings.LOCAL_FILE)
    )
    return (shared if local is None else local) is True


def claude(root: Path, loaded: Config | None) -> Iterator[Item]:
    threshold = Config.handoff_tokens if loaded is None else loaded.handoff_tokens
    for name, relative, local in (
        ("claude-settings", agent_settings.SETTINGS_FILE, False),
        ("claude-local-settings", agent_settings.LOCAL_FILE, True),
    ):
        text = read(root / relative)
        if text is None:
            missing = Item(name, BAD, f"{relative} が無いか、読めない", PLACE)
            yield Item(name, OK, f"{relative} は無い") if local and not (root / relative).exists() else missing
            continue
        found = agent_settings.problems(relative, text, threshold, local)
        fix = f"直し方: 指摘されたキーを直すか消す。{agent_settings.SETTINGS_FILE} の決めた値は uv run mad init --update で戻せる"
        yield judged(name, not found, f"{relative} に、検査を妨げる設定が無い", "。".join(found), fix)
    missing = silent(agents.AGENTS[agents.CLAUDE], table(root / agent_settings.SETTINGS_FILE))
    yield judged(
        "claude-hooks",
        plugin_on(root) or not missing,
        "検査を呼ぶ hook が有効になっている(この機械にプラグインが入っているかは、Claude Code の /hooks で見る)",
        f"{agent_settings.SETTINGS_FILE} でプラグイン {scaffold.PLUGIN} が有効でなく、検査を呼ぶ hook も書かれていない",
        PLUGIN_FIX,
    )


def adapter(root: Path, loaded: Config | None, name: str) -> Iterator[Item]:
    relative = FILES[name]
    folder = relative.partition("/")[0] + "/"
    missing = silent(agents.AGENTS[name], table(root / relative))
    yield judged(
        f"{name}-hooks",
        not missing,
        f"{relative} が検査の入口を呼ぶ",
        f"{relative} が無いか、検査の入口(uv run mad hook … --agent {name})を呼ばないイベントがある: {', '.join(missing)}",
        f"直し方: mkdir -p {folder} && uv run mad agents --hooks {name} > {relative} を実行して置き直す({BY_PERSON})",
    )
    yield judged(
        f"{name}-protected",
        loaded is not None and protected.is_protected(folder, loaded.protected),
        f"{folder} は保護する対象に入っている",
        f"{folder} が保護する対象に入っていない(エージェントが hook の設定を変えられる)",
        f'直し方: {config.CONFIG_FILE} の [tool.mad] の protected に "{folder}" を足す({BY_PERSON})',
    )
    if name == agents.CODEX:
        yield Item("codex-trust", NOTE, TRUST)


def sample(root: Path, name: str) -> str:
    target = str(root / config.CONFIG_FILE)
    if name == agents.ANTIGRAVITY:
        return json.dumps({"cwd": str(root), "toolCall": {"name": "edit_file", "args": {"Path": target}}})
    patch = f"*** Begin Patch\n*** Update File: {target}\n*** End Patch"
    tool, given = ("apply_patch", {"command": patch}) if name == agents.CODEX else ("Edit", {"file_path": target})
    return json.dumps({"hook_event_name": "PreToolUse", "cwd": str(root), "tool_name": tool, "tool_input": given})


def refusal(name: str, answer: str) -> str | None:
    data = init.settings_table(answer) or {}
    if name == agents.ANTIGRAVITY:
        return str(data.get("reason")) if data.get("decision") == "deny" else None
    output = boundary.table(data.get("hookSpecificOutput")) or {}
    return str(output.get("permissionDecisionReason")) if output.get("permissionDecision") == "deny" else None


def dry_run(root: Path, name: str) -> Item:
    text, answer = sample(root, name), io.StringIO()
    try:
        with redirect_stdout(answer):
            code = antigravity.run("pre", text) if name == agents.ANTIGRAVITY else hooks.pre(text, name)
        said = refusal(name, answer.getvalue()) if code == 0 else None
    except (*stop.FAILURES, gitio.GitError) as error:
        said = f"{type(error).__name__}: {error}"
    return judged(
        f"{name}-dry-run",
        said is not None and hooks.EDIT_REASON in said,
        f"{config.CONFIG_FILE} を編集する模擬の入力を、検査の入口が拒否した",
        f"{config.CONFIG_FILE} を編集する模擬の入力を、保護する対象として拒否しなかった(返った文: {said or 'なし'})",
        DRY_RUN_FIX,
    )


def targets(root: Path, only: str | None) -> tuple[str, ...]:
    if only is not None:
        return (only,)
    return (agents.CLAUDE, *(name for name, relative in FILES.items() if (root / relative).is_file()))


def examine(root: Path, only: str | None = None) -> tuple[Item, ...]:
    loaded, first = settings(root)
    chosen = targets(root, only)
    items = [
        first,
        commit_config(root),
        commit_hook(root),
        placed("instructions", root, scaffold.INSTRUCTION_FILE),
        placed("ledger", root, ledger.LEDGER_FILE),
    ]
    for name in chosen:
        items.extend(claude(root, loaded) if name == agents.CLAUDE else adapter(root, loaded, name))
        items.append(dry_run(root, name))
    if only is None:
        items.extend(
            Item(f"{name}-hooks", ABSENT, f"{relative} が無い。使うなら uv run mad doctor --agent {name} で点検する")
            for name, relative in FILES.items()
            if name not in chosen
        )
    return tuple(items)


def passed(items: Sequence[Item]) -> bool:
    return all(item.status != BAD for item in items)


def render(items: Sequence[Item]) -> str:
    lines = list[str]()
    for item in items:
        lines.extend((f"{item.status} {item.name}", f"    {item.message}", *([f"    {item.fix}"] if item.fix else [])))
    return "\n".join((*lines, "合格" if passed(items) else "不合格"))
