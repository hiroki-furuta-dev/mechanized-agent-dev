import json
from pathlib import Path

from mechanized_agent_dev import boundary, gitio
from mechanized_agent_dev.model import Config

RECORD_FILE = "mad-context.jsonl"
INPUT_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
WINDOW_KEY = "model_context_window"


def claude_tokens(event: dict[str, object]) -> int | None:
    usage = boundary.table((boundary.table(event.get("message")) or {}).get("usage"))
    if usage is None:
        return None
    counts = [usage.get(key) for key in INPUT_KEYS]
    return sum(count for count in counts if isinstance(count, int))


def codex_tokens(event: dict[str, object]) -> int | None:
    payload = boundary.table(event.get("payload")) or {}
    if payload.get("type") != "token_count":
        return None
    usage = boundary.table((boundary.table(payload.get("info")) or {}).get("last_token_usage")) or {}
    count = usage.get("input_tokens")
    return count if isinstance(count, int) else None


def codex_window(event: dict[str, object]) -> int | None:
    payload = boundary.table(event.get("payload")) or {}
    info = boundary.table(payload.get("info")) or payload
    size = info.get(WINDOW_KEY)
    return size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else None


def lines_of(transcript: Path) -> list[str]:
    try:
        return transcript.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []


def event_of(line: str) -> dict[str, object]:
    try:
        return boundary.table(boundary.json_value(line)) or {}
    except json.JSONDecodeError:
        return {}


def last_tokens(lines: list[str]) -> int | None:
    for line in reversed(lines):
        event = event_of(line)
        used = claude_tokens(event) if event.get("type") == "assistant" else codex_tokens(event)
        if used is not None:
            return used
    return None


def last_window(lines: list[str]) -> int | None:
    sizes = (codex_window(event_of(line)) for line in reversed(lines) if WINDOW_KEY in line)
    return next((size for size in sizes if size is not None), None)


def tokens(transcript: Path) -> int | None:
    return last_tokens(lines_of(transcript))


def limit(config: Config, window: int | None) -> int:
    if window is None:
        return config.handoff_tokens
    return min(config.handoff_tokens, int(window * config.handoff_ratio))


def notice(root: Path, transcript: object, session: object, config: Config) -> str | None:
    lines = lines_of(Path(transcript)) if isinstance(transcript, str) else []
    used, window = last_tokens(lines), last_window(lines)
    threshold = limit(config, window)
    asked = used is not None and used >= threshold
    record = {
        "session": session if isinstance(session, str) else None,
        "tokens": used,
        "asked": asked,
        "window": window,
        "threshold": threshold,
    }
    try:
        with (Path(gitio.git_dir(root)) / RECORD_FILE).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except (OSError, gitio.GitError):
        return None
    if not asked:
        return None
    return (
        f"文脈が {used} トークンになり、区切りのしきい値 {threshold} を超えた。ここで区切る: "
        "作業を commit し、新しいセッションで続きを始める。続きに要ることは、コミットの文と検査に残す"
    )
