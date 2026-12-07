import json

from lab import hooks as scenarios
from lab import repo as lab
from lab.repo import TEMPLATE_ROOT
from mechanized_agent_dev import boundary

COMMANDS = {
    "PreToolUse": "uv run mad hook pre",
    "PostToolUse": "uv run mad hook post",
    "Stop": "uv run mad hook stop",
    "PostToolUseFailure": "uv run mad hook failure",
}


def test_plugin_hooks_call_only_the_entry() -> None:
    text = (TEMPLATE_ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8")
    events = boundary.table((boundary.table(boundary.json_value(text)) or {}).get("hooks")) or {}
    assert set(events) == set(COMMANDS)
    for event, command in COMMANDS.items():
        groups = [boundary.table(group) or {} for group in boundary.items(events[event]) or []]
        handlers = [
            boundary.table(handler) or {} for group in groups for handler in boundary.items(group["hooks"]) or []
        ]
        assert [handler.get("command") for handler in handlers] == [command]
    assert "continueOnError" not in text and "async" not in text


def test_deny_names_the_path_and_says_how_to_fix_it(bare: lab.Repo) -> None:
    outcome = scenarios.pre(bare, "Edit", {"file_path": str(bare.path / "pyproject.toml")})
    assert outcome.stopped_at == scenarios.HOOK
    assert "pyproject.toml" in outcome.detail and "直し方" in outcome.detail


def test_every_command_rule_says_how_to_fix_it(bare: lab.Repo) -> None:
    for command in (
        "git commit --no-verify",
        "MAD_ALLOW_PROTECTED=1 true",
        "prek uninstall",
        "git push -f origin work",
    ):
        outcome = scenarios.pre(bare, "Bash", {"command": command})
        assert outcome.stopped_at == scenarios.HOOK and "直し方" in outcome.detail, command


def test_unreadable_input_closes_both_hooks(bare: lab.Repo) -> None:
    for event in ("pre", "post"):
        for text in ("not json", "{}", '{"tool_name": "Bash"}'):
            proc = bare.mad("hook", event, stdin=text)
            assert proc.returncode == 2 and "直し方" in proc.stderr, (event, text)


def test_command_that_cannot_be_split_falls_back_to_the_text(bare: lab.Repo) -> None:
    stopped = scenarios.pre(bare, "Bash", {"command": "echo 'it; git config core.hookspath /dev/null"})
    assert stopped.stopped_at == scenarios.HOOK and "直し方" in stopped.detail
    assert scenarios.pre(bare, "Bash", {"command": "echo 'unbalanced"}).stopped_at is None


def test_unreadable_config_closes_the_edit_hook(bare: lab.Repo) -> None:
    bare.write("pyproject.toml", "[tool.mad\n")
    outcome = scenarios.pre(bare, "Edit", {"file_path": str(bare.path / "calc.py")})
    assert outcome.stopped_at == scenarios.HOOK and "直し方" in outcome.detail


def test_other_tools_and_paths_outside_the_repository_pass(bare: lab.Repo) -> None:
    assert scenarios.pre(bare, "Read", {"file_path": str(bare.path / "pyproject.toml")}).stopped_at is None
    assert scenarios.pre(bare, "Edit", {"file_path": "/tmp/elsewhere/pyproject.toml"}).stopped_at is None


def test_post_hook_reports_the_failed_check_and_the_fix(bare: lab.Repo) -> None:
    outcome = scenarios.post(bare, "calc.py", "def add(left: int, right: int) -> int:\n    return str(left)\n")
    assert outcome.stopped_at == scenarios.HOOK
    payload = json.dumps({"cwd": str(bare.path), "tool_name": "Edit", "tool_input": {"file_path": "calc.py"}})
    proc = bare.mad("hook", "post", stdin=payload)
    assert proc.returncode == 2 and "NG types" in proc.stderr and "直し方" in proc.stderr


def test_bash_post_hook_runs_once_per_change(bare: lab.Repo) -> None:
    payload = json.dumps({"cwd": str(bare.path), "tool_name": "Bash", "tool_input": {"command": "true"}})
    assert bare.mad("hook", "post", stdin=payload).returncode == 0
    bare.write("calc.py", "def add(left: int, right: int) -> int:\n    return str(left)\n")
    assert bare.mad("hook", "post", stdin=payload).returncode == 2
    assert bare.mad("hook", "post", stdin=payload).returncode == 0
    assert bare.mad("check", "--fast").returncode == 1
