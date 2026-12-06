import json
from pathlib import Path

from mechanized_agent_dev import handoff


def line(kind: str, usage: dict[str, int] | None) -> str:
    return json.dumps({"type": kind, "message": {"usage": usage} if usage is not None else {}})


def test_tokens_reads_the_last_assistant_usage(tmp_path: Path) -> None:
    transcript = tmp_path / "t.jsonl"
    last = {"input_tokens": 3, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 20000, "output_tokens": 9}
    transcript.write_text(
        "\n".join((line("assistant", {"input_tokens": 1}), line("assistant", last), "not json", line("user", None))),
        encoding="utf-8",
    )
    assert handoff.tokens(transcript) == 20103


def test_tokens_is_none_without_a_readable_usage(tmp_path: Path) -> None:
    assert handoff.tokens(tmp_path / "missing.jsonl") is None
    empty = tmp_path / "e.jsonl"
    empty.write_text(line("user", None) + "\n", encoding="utf-8")
    assert handoff.tokens(empty) is None
