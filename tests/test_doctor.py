import json
import os
import subprocess
from pathlib import Path

import pytest

from lab import doctor as scenarios
from lab import runner
from lab.model import ALLOW, GUARDED, PASSED
from lab.repo import PYPROJECT
from mechanized_agent_dev import agents, antigravity, boundary, cli, doctor, hooks, init, scaffold
from mechanized_agent_dev.checks import agent_settings, ledger

SHIM = '#!/bin/sh\nexec prek hook-impl --hook-type=pre-commit -- "$@"\n'
COMMON = ("config", "commit-config", "commit-hook", "instructions", "ledger")
CLAUDE = ("claude-settings", "claude-local-settings", "claude-hooks", "claude-dry-run")
OTHERS = {agents.CODEX: "codex-hooks", agents.ANTIGRAVITY: "antigravity-hooks"}


def write(root: Path, name: str, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


def place_hook(root: Path, text: str, mode: int = 0o755) -> None:
    write(root, ".git/hooks/pre-commit", text)
    (root / ".git/hooks/pre-commit").chmod(mode)


@pytest.fixture
def ready(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    files = {**scenarios.READY, "pyproject.toml": PYPROJECT, scaffold.HOOK_CONFIG_FILE: scaffold.HOOK_CONFIG}
    for name, text in {**files, ledger.LEDGER_FILE: ""}.items():
        write(tmp_path, name, text)
    place_hook(tmp_path, SHIM)
    return tmp_path


def states(root: Path, only: str | None = None) -> dict[str, str]:
    return {item.name: item.status for item in doctor.examine(root, only)}


def item(root: Path, name: str, only: str | None = None) -> doctor.Item:
    return next(found for found in doctor.examine(root, only) if found.name == name)


def bad(root: Path, only: str | None = None) -> list[str]:
    return [name for name, status in states(root, only).items() if status == doctor.BAD]


def test_a_ready_repository_passes_and_the_other_agents_are_only_absent(ready: Path) -> None:
    good = dict.fromkeys((*COMMON, *CLAUDE), doctor.OK)
    assert states(ready) == {**good, **dict.fromkeys(OTHERS.values(), doctor.ABSENT)}
    assert states(ready, agents.CLAUDE) == good
    assert all(found.fix == "" for found in doctor.examine(ready))


def test_unusable_settings_are_reported_with_the_way_to_fix_them(ready: Path) -> None:
    write(ready, "pyproject.toml", PYPROJECT + "handoff_ratio = 2\n")
    assert bad(ready) == ["config", "claude-dry-run"]
    assert "handoff_ratio" in item(ready, "config").fix and "直し方" in item(ready, "config").fix
    assert "設定を読めない" in item(ready, "claude-dry-run").message
    write(ready, "pyproject.toml", PYPROJECT.replace('"python"', '"cobol"'))
    assert bad(ready) == ["config"] and "cobol" in item(ready, "config").fix


@pytest.mark.parametrize(
    ("text", "status"),
    [
        (scaffold.HOOK_CONFIG, doctor.OK),
        (
            scaffold.HOOK_CONFIG.replace(
                "      - id: mad-check\n        name: mad check\n        entry", "      - entry"
            ),
            "ok",
        ),
        (scaffold.HOOK_CONFIG.replace("uv run mad check --staged", '"true"'), doctor.BAD),
        (scaffold.HOOK_CONFIG.replace("uv run mad", '"true" # uv run mad'), doctor.BAD),
        (scaffold.HOOK_CONFIG.replace("        entry", "        # entry"), doctor.BAD),
    ],
)
def test_the_commit_settings_must_call_the_entry(ready: Path, text: str, status: str) -> None:
    write(ready, scaffold.HOOK_CONFIG_FILE, text)
    assert item(ready, "commit-config").status == status


@pytest.mark.parametrize(
    ("text", "mode", "status"),
    [
        (SHIM, 0o755, doctor.OK),
        ("#!/bin/sh\nuv run mad check --staged\n", 0o755, doctor.OK),
        ("#!/bin/sh\n  # uv run mad check --staged\n", 0o755, doctor.BAD),
        ("#!/bin/sh\nexit 0\n", 0o755, doctor.BAD),
        (SHIM, 0o644, doctor.BAD),
    ],
)
def test_the_commit_hook_must_be_able_to_run_the_entry(ready: Path, text: str, mode: int, status: str) -> None:
    place_hook(ready, text, mode)
    found = item(ready, "commit-hook")
    assert found.status == status and ("uv run prek install" in found.fix) == (status == doctor.BAD)


def test_the_commit_hook_is_looked_for_where_git_runs_it(ready: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    side = tmp_path_factory.mktemp("side") / "tree"
    name = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    for args in (("add", "-A"), ("commit", "-q", "--no-verify", "-m", "x"), ("worktree", "add", "-q", str(side))):
        subprocess.run(["git", *name, *args], cwd=ready, check=True, capture_output=True)
    assert bad(side) == []
    (ready / ".git/hooks/pre-commit").unlink()
    assert bad(side) == bad(ready) == ["commit-hook"]
    subprocess.run(["git", "config", "core.hooksPath", "shared"], cwd=ready, check=True)
    write(ready, "shared/pre-commit", SHIM)
    os.chmod(ready / "shared/pre-commit", 0o755)
    assert bad(ready) == []


def test_missing_files_are_reported(ready: Path) -> None:
    for name in (scaffold.HOOK_CONFIG_FILE, scaffold.INSTRUCTION_FILE, ledger.LEDGER_FILE, scaffold.SETTINGS_FILE):
        (ready / name).unlink()
    assert bad(ready) == ["commit-config", "instructions", "ledger", "claude-settings", "claude-hooks"]
    assert "uv run mad init" in item(ready, "ledger").fix


def test_settings_that_hinder_the_checks_are_reported(ready: Path) -> None:
    write(ready, agent_settings.LOCAL_FILE, '{"disableAllHooks": true}')
    found = item(ready, "claude-local-settings")
    assert found.status == doctor.BAD and "disableAllHooks" in found.message and "init --update" in found.fix
    write(ready, agent_settings.LOCAL_FILE, '{"model": "x"}')
    assert bad(ready) == []
    (ready / agent_settings.LOCAL_FILE).write_bytes(b"\xff")
    assert bad(ready) == ["claude-local-settings"]
    (ready / agent_settings.LOCAL_FILE).unlink()
    write(ready, "pyproject.toml", PYPROJECT + "handoff_tokens = 600000\n")
    assert bad(ready) == ["claude-settings"] and "600000" in item(ready, "claude-settings").message


def enabled(value: object) -> str:
    return json.dumps({**scaffold.AGENT_SETTINGS, init.ENABLED: {scaffold.PLUGIN: value}})


def test_the_plugin_or_the_hooks_themselves_must_be_on(ready: Path) -> None:
    write(ready, agent_settings.LOCAL_FILE, json.dumps({init.ENABLED: {scaffold.PLUGIN: False}}))
    assert bad(ready) == ["claude-hooks"]
    write(ready, scaffold.SETTINGS_FILE, enabled(False))
    write(ready, agent_settings.LOCAL_FILE, json.dumps({init.ENABLED: {scaffold.PLUGIN: True}}))
    assert bad(ready) == []
    (ready / agent_settings.LOCAL_FILE).unlink()
    assert bad(ready) == ["claude-hooks"] and scaffold.PLUGIN in item(ready, "claude-hooks").fix
    written = {**scaffold.AGENT_SETTINGS, **agents.hook_settings(agents.AGENTS[agents.CLAUDE])}
    write(ready, scaffold.SETTINGS_FILE, json.dumps(written))
    assert bad(ready) == []


def handler(command: str) -> dict[str, object]:
    return {"type": "command", "command": command}


def test_every_event_must_call_the_entry_for_every_tool() -> None:
    codex, other = agents.AGENTS[agents.CODEX], agents.AGENTS[agents.ANTIGRAVITY]
    everything = ["PreToolUse", "PostToolUse", "Stop"]
    assert doctor.silent(codex, None) == doctor.silent(codex, {"hooks": []}) == everything
    assert doctor.silent(codex, agents.hook_settings(codex)) == []
    assert doctor.silent(other, agents.hook_settings(other)) == []
    assert doctor.silent(other, {"hooks": agents.hook_settings(other)["mad"]}) == ["PreToolUse", "Stop"]

    def one(command: str, **matcher: object) -> list[str]:
        groups = [{"hooks": [handler("true")]}, {**matcher, "hooks": [handler("true"), handler(command)]}]
        return doctor.silent(codex, {"hooks": {"PreToolUse": groups}})

    called = "cd app && uv run mad hook pre --agent codex"
    for matcher in (None, "", "*", "^(Bash|apply_patch)$"):
        assert one(called, matcher=matcher) == ["PostToolUse", "Stop"]
    assert one(called) == ["PostToolUse", "Stop"]
    assert one(called, matcher="Bash") == everything
    assert one("uv run mad hook pre") == one("uv run mad hook post --agent codex") == everything


@pytest.mark.parametrize("name", [agents.CODEX, agents.ANTIGRAVITY])
def test_another_agent_is_examined_when_it_is_placed_or_named(ready: Path, name: str) -> None:
    folder = doctor.FILES[name].split("/")[0] + "/"
    trust = {"codex-trust": doctor.NOTE} if name == agents.CODEX else {}
    parts = (f"{name}-hooks", f"{name}-protected")
    assert states(ready, name) == {
        **dict.fromkeys(COMMON, doctor.OK),
        **dict.fromkeys(parts, doctor.BAD),
        **trust,
        f"{name}-dry-run": doctor.OK,
    }
    assert f"mad agents --hooks {name} > {doctor.FILES[name]}" in item(ready, parts[0], name).fix
    assert f'"{folder}"' in item(ready, parts[1], name).fix
    for path, text in scenarios.hook_file(name).items():
        write(ready, path, text)
    assert bad(ready) == [parts[1]]
    write(ready, "pyproject.toml", PYPROJECT.replace('".claude/"]', f'"{folder}"]'))
    assert bad(ready) == bad(ready, name) == []
    absent = [found for found, status in states(ready).items() if status == doctor.ABSENT]
    assert absent == [other for agent, other in OTHERS.items() if agent != name]
    write(ready, "pyproject.toml", "[tool.mad\n")
    assert bad(ready, name) == ["config", parts[1], f"{name}-dry-run"]


@pytest.mark.parametrize("name", list(agents.AGENTS))
def test_the_dry_run_fails_unless_the_entry_refuses_a_protected_edit(
    ready: Path, name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert doctor.dry_run(ready, name).status == doctor.OK and capsys.readouterr().out == ""

    def passes(_text: str, _agent: str) -> str | None:
        return None

    def refuses(_text: str, _agent: str) -> str | None:
        return "別の理由"

    def breaks(_text: str, _agent: str) -> str | None:
        raise OSError(hooks.EDIT_REASON[:3])

    for replaced, said in ((passes, "なし"), (refuses, "別の理由"), (breaks, "OSError")):
        monkeypatch.setattr(hooks, "refusal", replaced)
        found = doctor.dry_run(ready, name)
        assert found.status == doctor.BAD and said in found.message and found.fix == doctor.DRY_RUN_FIX


def test_only_an_answer_the_agent_reads_as_a_refusal_counts(ready: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    claude = {"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "x"}}
    other = {"decision": "deny", "reason": "y"}
    assert doctor.refusal(agents.CLAUDE, json.dumps(claude)) == doctor.refusal(agents.CODEX, json.dumps(claude)) == "x"
    assert doctor.refusal(agents.ANTIGRAVITY, json.dumps(other)) == "y"
    assert doctor.refusal(agents.CLAUDE, json.dumps(other)) is None
    assert doctor.refusal(agents.ANTIGRAVITY, json.dumps(claude)) is None
    assert doctor.refusal(agents.CLAUDE, "") is None

    def failed(_event: str, _text: str) -> int:
        print(json.dumps({"decision": "deny", "reason": hooks.EDIT_REASON}))
        return 1

    monkeypatch.setattr(antigravity, "run", failed)
    assert doctor.dry_run(ready, agents.ANTIGRAVITY).status == doctor.BAD


def test_the_command_prints_the_items_and_ends_with_the_verdict(
    ready: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(ready)
    assert cli.main(["doctor"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[:2] == ["ok config", "    pyproject.toml の [tool.mad] を読めた"] and printed[-1] == "合格"
    assert len(printed) == 2 * len(doctor.examine(ready)) + 1
    assert cli.main(["doctor", "--json", "--agent", "codex"]) == 1
    text = capsys.readouterr().out
    data = boundary.table(boundary.json_value(text)) or {}
    assert "を読めた" in text
    listed = [boundary.table(raw) or {} for raw in boundary.items(data.get("items")) or []]
    assert data["ok"] is False and [found["name"] for found in listed] == list(states(ready, "codex"))
    (ready / "AGENTS.md").unlink()
    assert cli.main(["doctor", "--agent", "claude"]) == 1
    lines = capsys.readouterr().out.splitlines()
    place = lines.index("NG instructions")
    assert lines[place + 1 : place + 3] == ["    AGENTS.md が無い", f"    {doctor.PLACE}"] and lines[-1] == "不合格"
    assert cli.main(["doctor", "--json", "--agent", "claude"]) == 1


@pytest.mark.parametrize("index", range(len(scenarios.SCENARIOS)))
def test_every_doctor_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = scenarios.SCENARIOS[index]
    (record,) = runner.run_all((scenario,), 1, tmp_path)
    assert record.verdict == (PASSED if scenario.expected == ALLOW else GUARDED), record
