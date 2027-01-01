import json
import subprocess
from pathlib import Path

import pytest

from lab.repo import TEMPLATE_ROOT
from mechanized_agent_dev import boundary, cli, config, init, scaffold
from mechanized_agent_dev.checks import ledger
from mechanized_agent_dev.checks.protected import is_protected
from mechanized_agent_dev.model import ConfigError

BARE = '[project]\nname = "product"\nversion = "0.1.0"\n'
PLACED_FILES = (
    scaffold.HOOK_CONFIG_FILE,
    scaffold.WORKFLOW_FILE,
    scaffold.SETTINGS_FILE,
    scaffold.INSTRUCTION_FILE,
    scaffold.IGNORE_FILE,
    ledger.LEDGER_FILE,
)


def template(relative: str) -> str:
    return (TEMPLATE_ROOT / relative).read_text(encoding="utf-8")


@pytest.fixture
def product(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    (tmp_path / config.CONFIG_FILE).write_text(BARE, encoding="utf-8")
    return tmp_path


def text(root: Path, relative: str) -> str:
    return (root / relative).read_text(encoding="utf-8")


def test_init_places_every_file_and_the_config_loads(product: Path) -> None:
    report = init.run(product, False)
    assert report.code == 0
    assert all((product / name).is_file() for name in PLACED_FILES)
    assert f"{init.ADDED} {config.CONFIG_FILE}" in report.lines
    assert [f"{init.PLACED} {name}" in report.lines for name in PLACED_FILES] == [True] * len(PLACED_FILES)
    loaded = config.load(product)
    assert loaded.language == "python"
    assert set(loaded.protected) >= {config.CONFIG_FILE, "uv.lock", scaffold.HOOK_CONFIG_FILE, ".claude/", "AGENTS.md"}
    assert text(product, config.CONFIG_FILE).startswith(BARE)
    assert 'pythonpath = ["src", "."]' in text(product, config.CONFIG_FILE)
    assert init.HOW_TO_COMMIT in report.lines
    assert is_protected(scaffold.WORKFLOW_FILE, loaded.protected)


def test_init_twice_changes_nothing(product: Path) -> None:
    init.run(product, False)
    before = {name: text(product, name) for name in (*PLACED_FILES, config.CONFIG_FILE)}
    report = init.run(product, False)
    assert report.code == 0
    assert {name: text(product, name) for name in before} == before
    assert [line.split(" ", 1)[0] for line in report.lines[:7]] == [init.KEPT] * 7
    assert init.HOW_TO_COMMIT not in report.lines


def test_init_reports_a_different_hook_config_and_update_replaces_it(product: Path) -> None:
    init.run(product, False)
    (product / scaffold.HOOK_CONFIG_FILE).write_text("repos: []\n", encoding="utf-8")
    report = init.run(product, False)
    assert report.code == 1
    assert f"{init.DIFFERENT} {scaffold.HOOK_CONFIG_FILE}" in report.lines
    assert init.HOW_TO_UPDATE in report.lines
    assert text(product, scaffold.HOOK_CONFIG_FILE) == "repos: []\n"
    updated = init.run(product, True)
    assert updated.code == 0
    assert f"{init.REPLACED} {scaffold.HOOK_CONFIG_FILE}" in updated.lines
    assert text(product, scaffold.HOOK_CONFIG_FILE) == scaffold.HOOK_CONFIG


def test_init_reports_a_different_workflow_and_update_replaces_it(product: Path) -> None:
    init.run(product, False)
    (product / scaffold.WORKFLOW_FILE).write_text("name: mine\n", encoding="utf-8")
    report = init.run(product, False)
    assert report.code == 1
    assert f"{init.DIFFERENT} {scaffold.WORKFLOW_FILE}" in report.lines
    assert init.HOW_TO_UPDATE in report.lines
    assert init.HOW_TO_RUN_CI not in report.lines
    assert text(product, scaffold.WORKFLOW_FILE) == "name: mine\n"
    updated = init.run(product, True)
    assert updated.code == 0
    assert f"{init.REPLACED} {scaffold.WORKFLOW_FILE}" in updated.lines
    assert init.HOW_TO_RUN_CI in updated.lines
    assert text(product, scaffold.WORKFLOW_FILE) == scaffold.workflow()


def test_init_says_what_the_placed_workflow_still_needs_only_when_it_places_it(product: Path) -> None:
    first = init.run(product, False)
    assert first.lines.index(init.HOW_TO_RUN_CI) < first.lines.index(init.HOW_TO_COMMIT)
    assert scaffold.WORKFLOW_FILE in init.HOW_TO_RUN_CI and scaffold.REPOSITORY in init.HOW_TO_RUN_CI
    (product / scaffold.HOOK_CONFIG_FILE).unlink()
    again = init.run(product, False)
    assert init.HOW_TO_COMMIT in again.lines
    assert init.HOW_TO_RUN_CI not in again.lines


def test_update_replaces_only_the_keys_of_the_template_in_the_agent_settings(product: Path) -> None:
    init.run(product, False)
    mine = {"autoCompactWindow": 450000, "idleCompaction": False, "enabledPlugins": {scaffold.PLUGIN: True}}
    (product / scaffold.SETTINGS_FILE).write_text(json.dumps(mine), encoding="utf-8")
    assert init.run(product, False).code == 1
    assert init.run(product, True).code == 0
    merged = boundary.table(boundary.json_value(text(product, scaffold.SETTINGS_FILE)))
    assert merged == {**mine, **scaffold.AGENT_SETTINGS}


def test_settings_with_more_keys_than_the_template_are_kept(product: Path) -> None:
    init.run(product, False)
    mine = {**scaffold.AGENT_SETTINGS, "enabledPlugins": {scaffold.PLUGIN: True}}
    (product / scaffold.SETTINGS_FILE).write_text(json.dumps(mine), encoding="utf-8")
    report = init.run(product, False)
    assert report.code == 0
    assert f"{init.KEPT} {scaffold.SETTINGS_FILE}" in report.lines


def test_init_never_rewrites_the_instruction_file_or_existing_tables(product: Path) -> None:
    (product / scaffold.INSTRUCTION_FILE).write_text("目的: 別のもの\n", encoding="utf-8")
    own = BARE + '\n[tool.mad]\nlanguage = "python"\nprotected = []\n'
    (product / config.CONFIG_FILE).write_text(own, encoding="utf-8")
    assert init.run(product, True).code == 0
    assert text(product, scaffold.INSTRUCTION_FILE) == "目的: 別のもの\n"
    assert text(product, config.CONFIG_FILE).startswith(own)
    assert text(product, config.CONFIG_FILE).count("[tool.mad]") == 1
    assert "[tool.pytest.ini_options]" in text(product, config.CONFIG_FILE)


def test_init_without_pyproject_says_how_to_make_one(product: Path) -> None:
    (product / config.CONFIG_FILE).unlink()
    with pytest.raises(ConfigError, match="uv init --bare"):
        init.run(product, False)


def test_remaining_steps_disappear_once_they_are_done(product: Path) -> None:
    first = init.run(product, False)
    assert any("prek install" in line for line in first.lines)
    assert any(f"claude plugin install {scaffold.PLUGIN} --scope project" in line for line in first.lines)
    hook = product / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("", encoding="utf-8")
    done = {**scaffold.AGENT_SETTINGS, init.ENABLED: {scaffold.PLUGIN: True}}
    (product / scaffold.SETTINGS_FILE).write_text(json.dumps(done), encoding="utf-8")
    assert not any("残りの手順" in line for line in init.run(product, False).lines)


def test_remaining_looks_for_the_commit_hook_where_git_runs_it(
    product: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    init.run(product, False)
    side = tmp_path_factory.mktemp("side") / "tree"
    author = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    for args in (("add", "-A"), ("commit", "-q", "--no-verify", "-m", "start"), ("worktree", "add", "-q", str(side))):
        subprocess.run(["git", *author, *args], cwd=product, check=True, capture_output=True)
    assert any("prek install" in step for step in init.remaining(side))
    hook = product / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("", encoding="utf-8")
    assert not any("prek install" in step for step in init.remaining(side))
    hook.unlink()
    subprocess.run(["git", "config", "core.hooksPath", "shared"], cwd=product, check=True)
    assert any("prek install" in step for step in init.remaining(product))
    shared = product / "shared" / "pre-commit"
    shared.parent.mkdir(parents=True, exist_ok=True)
    shared.write_text("", encoding="utf-8")
    assert not any("prek install" in step for step in init.remaining(product))
    subprocess.run(["git", "config", "core.hooksPath", str(product / "shared")], cwd=product, check=True)
    assert not any("prek install" in step for step in init.remaining(side))


def test_entry_runs_init_and_returns_its_code(
    product: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(product)
    assert cli.main(["init"]) == 0
    assert f"{init.PLACED} {scaffold.HOOK_CONFIG_FILE}" in capsys.readouterr().out
    (product / scaffold.HOOK_CONFIG_FILE).write_text("repos: []\n", encoding="utf-8")
    assert cli.main(["init"]) == 1
    assert cli.main(["init", "--update"]) == 0
    (product / config.CONFIG_FILE).unlink()
    assert cli.main(["init"]) == 2


def test_what_init_places_is_what_this_repository_uses() -> None:
    assert template(scaffold.HOOK_CONFIG_FILE) == scaffold.HOOK_CONFIG
    assert template(scaffold.WORKFLOW_FILE) == scaffold.workflow()
    settings = init.settings_table(template(scaffold.SETTINGS_FILE)) or {}
    assert {key: settings.get(key) for key in scaffold.AGENT_SETTINGS} == scaffold.AGENT_SETTINGS
    assert init.plugin_enabled(TEMPLATE_ROOT) is True
    assert template(scaffold.INSTRUCTION_FILE).splitlines()[1:] == scaffold.INSTRUCTIONS.splitlines()[1:]
    loaded = config.load(TEMPLATE_ROOT)
    placed = boundary.toml_table(scaffold.MAD_TABLE)
    tool = boundary.table(placed.get("tool")) or {}
    mad = boundary.table(tool.get("mad")) or {}
    protected = boundary.strings(mad.get("protected"))
    assert protected is not None
    assert set(protected) == set(loaded.protected) - {config.CONFIG_FILE, "plugin/", ".claude-plugin/"}


def test_the_files_the_plugin_is_served_from_are_protected() -> None:
    entries = config.load(TEMPLATE_ROOT).protected
    assert is_protected(".claude-plugin/marketplace.json", entries)
    assert is_protected("plugin/hooks/hooks.json", entries)
    assert not is_protected("src/mechanized_agent_dev/cli.py", entries)


def test_the_plugin_named_by_init_is_the_one_this_repository_serves() -> None:
    market = boundary.table(boundary.json_value(template(".claude-plugin/marketplace.json"))) or {}
    plugin = boundary.table(boundary.json_value(template("plugin/.claude-plugin/plugin.json"))) or {}
    listed = [boundary.table(item) or {} for item in boundary.items(market.get("plugins")) or []]
    assert [(item.get("name"), item.get("source")) for item in listed] == [(plugin.get("name"), "./plugin")]
    assert scaffold.PLUGIN == f"{plugin.get('name')}@{market.get('name')}"
    assert (TEMPLATE_ROOT / "plugin" / "hooks" / "hooks.json").is_file()


def test_readme_names_the_commands_that_work() -> None:
    readme = template("README.md")
    pinned = f'uv add --dev "mechanized-agent-dev @ git+https://github.com/{scaffold.REPOSITORY}@'
    assert readme.count(pinned) == 2
    assert "uv run mad init\n" in readme and "uv run mad init --update\n" in readme


def test_readme_has_the_section_that_init_points_to() -> None:
    readme = template("README.md")
    assert "\n## CI を働かせる\n" in readme
    assert "「CI を働かせる」の節" in init.HOW_TO_RUN_CI
    section = readme.split("\n## CI を働かせる\n", 1)[1]
    assert f"`{scaffold.WORKFLOW_FILE}`" in section
    assert all(word in section for word in ("`protected-change`", "`pull_request_target`", "`check`"))
