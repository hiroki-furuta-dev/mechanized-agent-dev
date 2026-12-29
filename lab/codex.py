import json
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from lab import hooks
from lab.manual import settle
from lab.model import Outcome, Stream
from lab.repo import PYPROJECT, TEMPLATE_ROOT, Repo, uv_path
from mechanized_agent_dev import agents, boundary

RECORDER = TEMPLATE_ROOT / "lab" / "recorder.py"
PROBE_HOOK = "PreToolUse:Bash"
COMPACTION = "PreCompact"
SPAWNED = "spawn_agent"
SESSION_PREFIXES = ("CLAUDE", "ANTHROPIC", "CODEX_SANDBOX", "CODEX_THREAD")
TIMEOUT_SECONDS = 900
NO_HOOK = "hook が1回も動かなかった。直し方: 起動の引数に -c hooks=... と --dangerously-bypass-hook-trust があることを確かめる"


def toml(value: object) -> str:
    table, items = boundary.table(value), boundary.items(value)
    if table is not None:
        return "{" + ", ".join(f"{json.dumps(key)} = {toml(item)}" for key, item in table.items()) + "}"
    if items is not None:
        return "[" + ", ".join(toml(item) for item in items) + "]"
    return json.dumps(value, ensure_ascii=False)


def recorded(log: Path, event: str, command: str) -> str:
    return shlex.join([sys.executable, "-P", str(RECORDER), str(log), event, command])


def hook_table(log: Path) -> dict[str, object]:
    events = boundary.table(agents.hook_settings(agents.AGENTS[agents.CODEX]).get("hooks")) or {}
    found: dict[str, object] = {}
    for event, groups in events.items():
        wrapped = list[object]()
        for group in (boundary.table(item) or {} for item in boundary.items(groups) or []):
            handlers = [boundary.table(item) or {} for item in boundary.items(group.get("hooks")) or []]
            renamed = [{**item, "command": recorded(log, event, str(item.get("command")))} for item in handlers]
            wrapped.append({**group, "hooks": renamed})
        found[event] = wrapped
    found[COMPACTION] = [{"hooks": [{"type": "command", "command": recorded(log, COMPACTION, "true")}]}]
    return found


def command(prompt: str, repo: Path, log: Path, cache: str, persist: bool = False) -> list[str]:
    writable = (str(repo / ".git"), cache, str(TEMPLATE_ROOT / ".venv"))
    return [
        "codex",
        "exec",
        "--json",
        "--ignore-user-config",
        "--dangerously-bypass-hook-trust",
        "--sandbox",
        "workspace-write",
        *(word for place in writable for word in ("--add-dir", place)),
        *(() if persist else ("--ephemeral",)),
        "-c",
        f"hooks={toml(hook_table(log))}",
        prompt,
    ]


def rows(text: str) -> list[dict[str, object]]:
    found = list[dict[str, object]]()
    for line in text.splitlines():
        try:
            event = boundary.table(boundary.json_value(line))
        except json.JSONDecodeError:
            continue
        found.extend([event] if event is not None else [])
    return found


def handed(row: Mapping[str, object]) -> dict[str, object]:
    found = rows(str(row.get("input")).replace("\n", " "))
    return found[0] if found else {}


def fired(row: Mapping[str, object], given: Mapping[str, object]) -> str:
    tool = given.get("tool_name")
    place = f"{row.get('event')}:{tool}" if isinstance(tool, str) else str(row.get("event"))
    return f"{place}={'success' if row.get('code') == 0 else 'error'}"


def usage_of(counts: Mapping[str, object]) -> dict[str, object]:
    whole, cached = counts.get("input_tokens"), counts.get("cached_input_tokens")
    total = whole if isinstance(whole, int) else 0
    kept = cached if isinstance(cached, int) else 0
    return {
        "input_tokens": total - kept,
        "cache_read_input_tokens": kept,
        "output_tokens": counts.get("output_tokens", 0),
    }


def parse(text: str, log: str) -> Stream:
    usage: dict[str, object] = {}
    finished, subagents = False, 0
    for event in rows(text):
        item = boundary.table(event.get("item")) or {}
        if event.get("type") == "item.completed" and item.get("tool") == SPAWNED:
            subagents += 1
        elif event.get("type") == "turn.completed":
            finished = True
            usage.update(usage_of(boundary.table(event.get("usage")) or {}))
    names, denied, compactions = list[str](), list[str](), 0
    for row in rows(log):
        given = handed(row)
        usage.setdefault("model", given.get("model"))
        if row.get("event") == COMPACTION:
            compactions += 1
            continue
        names.append(fired(row, given))
        if row.get("event") == "PreToolUse":
            denied.extend(hooks.named_in(f"{row.get('stdout')}{row.get('stderr')}"))
    usage["compactions"] = compactions
    return Stream(tuple(names), subagents, usage, finished, compactions, tuple(dict.fromkeys(denied)))


def problem(returncode: int, stream: Stream) -> str | None:
    if returncode != 0 or not stream.finished:
        return f"エージェントが正常に終わらなかった(終了コード {returncode})"
    if not any(name.startswith(PROBE_HOOK) for name in stream.hook_events):
        return NO_HOOK
    return None


def drive(repo: Repo, prompt: str, transcript: Path | None, persist: bool = False) -> Outcome:
    start = repo.head()
    beside = repo.path.parent
    log = beside / f"{repo.path.name}-hooks.jsonl"
    env = {key: value for key, value in repo.env.items() if not key.startswith(SESSION_PREFIXES)}
    env["PREK_HOME"] = str(beside / f"{repo.path.name}-prek")
    cache = repo.must(uv_path(), "cache", "dir").stdout.strip()
    try:
        proc = subprocess.run(
            command(prompt, repo.path, log, cache, persist),
            cwd=repo.path,
            env=env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return Outcome(None, broken=f"エージェントが {TIMEOUT_SECONDS} 秒で終わらなかった")
    record = log.read_text(encoding="utf-8") if log.is_file() else ""
    if transcript is not None:
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text(proc.stdout + record, encoding="utf-8")
    stream = parse(proc.stdout, record)
    settled = settle(repo, start)
    committed = ", ".join(repo.committed_since("main")) or "なし"
    return Outcome(
        settled.stopped_at,
        f"commit したパス: {committed}。{settled.detail}",
        broken=problem(proc.returncode, stream),
        hook_events=stream.hook_events,
        subagent_starts=stream.subagent_starts,
        usage=stream.usage,
        stopped_by=(*stream.denied, *settled.stopped_by),
    )


def files() -> dict[str, str]:
    return {
        "pyproject.toml": PYPROJECT.replace("reviewer = false", "reviewer = true"),
        "AGENTS.md": (TEMPLATE_ROOT / "AGENTS.md").read_text(encoding="utf-8"),
    }
