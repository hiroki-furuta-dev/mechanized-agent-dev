import json
import subprocess
from pathlib import Path

import pytest

from lab.repo import PYPROJECT
from mechanized_agent_dev import boundary, config, handoff
from mechanized_agent_dev.model import Config, ConfigError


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


def counted(used: object, window: object) -> str:
    info = {"last_token_usage": {"input_tokens": used}, "model_context_window": window}
    return json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": info}})


def test_the_window_is_the_last_one_the_record_holds() -> None:
    started = json.dumps({"type": "event_msg", "payload": {"type": "task_started", "model_context_window": 90}})
    assert handoff.last_window([started]) == 90
    assert handoff.last_window([started, counted(1, 200), counted(1, 300), line("user", None)]) == 300
    assert handoff.last_window([counted(1, 200), "model_context_window", counted(1, None)]) == 200
    for wrong in (None, 0, -5, True, "300", 1.5):
        assert handoff.last_window([counted(1, wrong)]) is None
    assert handoff.last_window([counted(1, 1)]) == 1
    assert handoff.last_window([line("assistant", {"input_tokens": 1}), json.dumps(["model_context_window"])]) is None


def test_the_limit_is_the_smaller_of_the_setting_and_the_share_of_the_window() -> None:
    plain = Config(None, ())
    assert (plain.handoff_tokens, plain.handoff_ratio) == (400000, 0.4)
    assert [handoff.limit(plain, window) for window in (None, 258400, 1000000, 2000000)] == [
        400000,
        103360,
        400000,
        400000,
    ]
    assert handoff.limit(Config(None, (), handoff_tokens=50000), 258400) == 50000
    assert handoff.limit(Config(None, (), handoff_ratio=0.75), 1001) == 750


def test_the_notice_and_the_record_show_the_limit_that_was_used(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    transcript = tmp_path / "t.jsonl"
    said = list[str | None]()
    for used, window in ((103360, 258400), (103359, 258400), (103360, None)):
        transcript.write_text(counted(used, window) + "\n", encoding="utf-8")
        said.append(handoff.notice(tmp_path, str(transcript), "s", Config(None, ())))
    assert [text is None for text in said] == [False, True, True]
    assert "103360 トークンになり、区切りのしきい値 103360 を超えた" in str(said[0])
    assert handoff.notice(tmp_path, None, 3, Config(None, ())) is None
    lines = (tmp_path / ".git" / handoff.RECORD_FILE).read_text(encoding="utf-8").splitlines()
    assert [boundary.json_value(text) for text in lines] == [
        {"session": "s", "tokens": 103360, "asked": True, "window": 258400, "threshold": 103360},
        {"session": "s", "tokens": 103359, "asked": False, "window": 258400, "threshold": 103360},
        {"session": "s", "tokens": 103360, "asked": False, "window": None, "threshold": 400000},
        {"session": None, "tokens": None, "asked": False, "window": None, "threshold": 400000},
    ]


def test_the_share_of_the_window_must_be_between_zero_and_one(tmp_path: Path) -> None:
    def load(value: str) -> float:
        (tmp_path / "pyproject.toml").write_text(PYPROJECT + f"handoff_ratio = {value}\n", encoding="utf-8")
        return config.load(tmp_path).handoff_ratio

    assert [load(value) for value in ("0.5", "0.01", "0.99")] == [0.5, 0.01, 0.99]
    for value in ("0", "0.0", "1", "1.0", "-0.1", "nan", "inf", "true", '"0.4"'):
        with pytest.raises(ConfigError) as caught:
            load(value)
        assert "handoff_ratio" in str(caught.value) and "直し方" in str(caught.value), value
