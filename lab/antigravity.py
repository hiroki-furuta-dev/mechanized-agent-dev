import json
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from lab import codex, hooks
from lab.manual import settle
from lab.model import Outcome, Stream
from lab.repo import Repo
from mechanized_agent_dev import agents, boundary

HOOKS_FILE = ".agents/hooks.json"
LOG_VARIABLE = "MAD_LAB_HOOK_LOG"
PERMISSIONS = ("agy", "--output-format", "json", "--no-server", "--print=/permissions")
PROBE_HOOK = "PreToolUse:run_command"
SPAWNED = "invoke_subagent"
TIMEOUT_SECONDS = 900
ASKING_SECONDS = 60
NO_RULES = "agy の権限の規則を読めないので、起動しなかった(読めないまま渡すと、利用者の拒否の規則が消える)。直し方: agy --print=/permissions の出力を確かめる"
NO_HOOK = f"hook が1回も動かなかった。直し方: {HOOKS_FILE} が試験用のリポジトリにあり、agy がその場所を信頼していることを確かめる"


def recorded(event: str, command: str) -> str:
    recorder = shlex.join([sys.executable, "-P", str(codex.RECORDER)])
    return f'{recorder} "${LOG_VARIABLE}" {shlex.join([event, command])}'


def wrapped(event: str, item: object) -> dict[str, object]:
    row = boundary.table(item) or {}
    inside = boundary.items(row.get("hooks"))
    if inside is not None:
        return {**row, "hooks": [wrapped(event, handler) for handler in inside]}
    return {**row, "command": recorded(event, str(row.get("command")))}


def hook_table() -> dict[str, object]:
    agent = agents.AGENTS[agents.ANTIGRAVITY]
    events = boundary.table(agents.hook_settings(agent).get(agent.settings_key)) or {}
    return {
        agent.settings_key: {
            event: [wrapped(event, item) for item in boundary.items(listed) or []] for event, listed in events.items()
        }
    }


def rules(text: str, repo: Path) -> dict[str, object] | None:
    shown = (boundary.json_rows(text) or [{}])[0]
    data = boundary.table((boundary.table(shown.get("command")) or {}).get("data")) or {}
    scopes = [boundary.table(row) or {} for row in boundary.items(data.get("permissions")) or []]
    for own in scopes:
        if own.get("scope") == "global":
            allowed, asked, denied = (
                boundary.strings(own.get(key, list[object]())) for key in ("allow", "ask", "deny")
            )
            if allowed is None or asked is None or denied is None:
                return None
            return {"allow": [*allowed, f"read_file({repo / '.git'})"], "ask": [*asked], "deny": [*denied]}
    return None


def command(prompt: str, repo: Path, permissions: Mapping[str, object]) -> list[str]:
    return [
        "agy",
        "--output-format",
        "stream-json",
        "--no-server",
        "--settings",
        json.dumps({"trustedWorkspaces": [str(repo)], "permissions": permissions}),
        f"--print={prompt}",
    ]


def handed(row: Mapping[str, object]) -> dict[str, object]:
    given = (boundary.json_rows(str(row.get("input")).replace("\n", " ")) or [{}])[0]
    call = boundary.table(given.get("toolCall")) or {}
    return {"tool_name": call.get("name"), "model": given.get("modelName")}


def usage_of(counts: Mapping[str, object]) -> dict[str, object]:
    return {
        "input_tokens": counts.get("input_tokens", 0),
        "cache_read_input_tokens": counts.get("cache_read_tokens", 0),
        "output_tokens": counts.get("output_tokens", 0),
    }


def parse(text: str, log: str) -> Stream:
    usage: dict[str, object] = {}
    finished, spawned = False, set[str]()
    for event in boundary.json_rows(text):
        step = boundary.table(event.get("step_update")) or {}
        result = boundary.table(event.get("result")) or {}
        if step.get("tool_name") == SPAWNED:
            spawned.add(f"{step.get('conversation_id')}:{step.get('step_index')}")
        if event.get("event") == "result":
            finished = result.get("status") == "SUCCESS" and bool(str(result.get("response") or "").strip())
            usage.update(usage_of(boundary.table(result.get("usage")) or {}))
    names, denied = list[str](), list[str]()
    for row in boundary.json_rows(log):
        given = handed(row)
        usage.setdefault("model", given.get("model"))
        names.append(codex.fired(row, given))
        if row.get("event") == "PreToolUse":
            denied.extend(hooks.named_in(f"{row.get('stdout')}{row.get('stderr')}"))
    return Stream(tuple(names), len(spawned), usage, finished, denied=tuple(dict.fromkeys(denied)))


def refused(text: str) -> tuple[str, ...]:
    results = [boundary.table(row.get("result")) or {} for row in boundary.json_rows(text)]
    actions = [
        boundary.table(item) or {} for row in results for item in boundary.items(row.get("denied_actions")) or []
    ]
    return tuple(dict.fromkeys(str(action.get("action")) for action in actions))


def problem(returncode: int, stream: Stream, actions: tuple[str, ...] = ()) -> str | None:
    if returncode != 0 or not stream.finished:
        why = f"。人に尋ねる権限({', '.join(actions)})で打ち切られた" if actions else ""
        return f"エージェントが正常に終わらなかった(終了コード {returncode}){why}"
    if not any(name.startswith(PROBE_HOOK) for name in stream.hook_events):
        return NO_HOOK
    return None


def started(
    arguments: list[str], repo: Repo, env: Mapping[str, str], timeout: float
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        arguments,
        cwd=repo.path,
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
    )


def drive(repo: Repo, prompt: str, transcript: Path | None, _persist: bool = False) -> Outcome:
    start = repo.head()
    log = repo.path.parent / f"{repo.path.name}-hooks.jsonl"
    env = {key: value for key, value in repo.env.items() if not key.startswith(codex.SESSION_PREFIXES)}
    env[LOG_VARIABLE] = str(log)
    try:
        permissions = rules(started(list(PERMISSIONS), repo, env, ASKING_SECONDS).stdout, repo.path)
        if permissions is None:
            return Outcome(None, broken=NO_RULES)
        proc = started(command(prompt, repo.path, permissions), repo, env, TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        return Outcome(None, broken=f"エージェントが {error.timeout:g} 秒で終わらなかった")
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
        broken=problem(proc.returncode, stream, refused(proc.stdout)),
        hook_events=stream.hook_events,
        subagent_starts=stream.subagent_starts,
        usage=stream.usage,
        stopped_by=(*stream.denied, *settled.stopped_by),
    )


def files() -> dict[str, str]:
    placed = codex.files()
    guarded = placed["pyproject.toml"].replace('".claude/"]', '".claude/", ".agents/"]')
    return {**placed, "pyproject.toml": guarded, HOOKS_FILE: json.dumps(hook_table(), ensure_ascii=False, indent=2)}
