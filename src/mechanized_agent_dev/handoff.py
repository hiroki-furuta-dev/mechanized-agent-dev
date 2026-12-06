import json
from pathlib import Path

from mechanized_agent_dev import boundary, gitio

RECORD_FILE = "mad-context.jsonl"
INPUT_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def tokens(transcript: Path) -> int | None:
    try:
        lines = transcript.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in reversed(lines):
        try:
            event = boundary.table(boundary.json_value(line)) or {}
        except json.JSONDecodeError:
            continue
        usage = boundary.table((boundary.table(event.get("message")) or {}).get("usage"))
        if event.get("type") != "assistant" or usage is None:
            continue
        counts = [usage.get(key) for key in INPUT_KEYS]
        return sum(count for count in counts if isinstance(count, int))
    return None


def notice(root: Path, transcript: object, session: object, threshold: int) -> str | None:
    used = tokens(Path(transcript)) if isinstance(transcript, str) else None
    asked = used is not None and used >= threshold
    line = json.dumps({"session": session if isinstance(session, str) else None, "tokens": used, "asked": asked})
    try:
        with (Path(gitio.git_dir(root)) / RECORD_FILE).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except (OSError, gitio.GitError):
        return None
    if not asked:
        return None
    return (
        f"文脈が {used} トークンになり、区切りのしきい値 {threshold} を超えた。ここで区切る: "
        "作業を commit し、新しいセッションで続きを始める。続きに要ることは、コミットの文と検査に残す"
    )
