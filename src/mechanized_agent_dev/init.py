import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import boundary, config, gitio, scaffold
from mechanized_agent_dev.checks import ledger
from mechanized_agent_dev.model import ConfigError

PYTHON = "python"
PLACED = "置いた"
KEPT = "そのまま"
REPLACED = "置き換えた"
DIFFERENT = "雛形と違う"
ADDED = "表を足した"
ENABLED = "enabledPlugins"
CHANGING = frozenset({PLACED, REPLACED, ADDED})
NO_CONFIG = (
    f"{config.CONFIG_FILE} が無い。直し方: uv init --bare を実行して {config.CONFIG_FILE} を作ってから、"
    "もう一度 uv run mad init を実行する"
)
HOW_TO_UPDATE = (
    "直し方: uv run mad init --update を実行して、雛形の中身に置き換える"
    "(設定のファイルは、雛形が決めるキーだけを置き換え、ほかのキーは残す)。"
    "置き換えずに使うなら、何もしない(この違いは、init を実行するたびに出る)"
)
HOW_TO_RUN_CI = (
    f"{scaffold.WORKFLOW_FILE} を置いた。GitHub の側の設定(承認の Environment、Actions の方針、必須の検査)が済むまで、"
    f"この workflow は働かない。手順は https://github.com/{scaffold.REPOSITORY} の README の「CI を働かせる」の節。"
    "設定はリポジトリの管理者が画面で行う"
)
HOW_TO_COMMIT = (
    "置いたファイルには保護する対象が含まれる。エージェントは commit できないので、"
    "人が MAD_ALLOW_PROTECTED=1 git commit で commit する"
)


@dataclass(frozen=True)
class Report:
    code: int
    lines: tuple[str, ...]


def settings_table(text: str) -> dict[str, object] | None:
    try:
        return boundary.table(boundary.json_value(text))
    except json.JSONDecodeError:
        return None


def settings_match(text: str) -> bool:
    table = settings_table(text)
    return table is not None and all(table.get(key) == value for key, value in scaffold.AGENT_SETTINGS.items())


def settings_merged(text: str) -> str:
    return scaffold.settings_text({**(settings_table(text) or {}), **scaffold.AGENT_SETTINGS})


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def starter(root: Path, name: str, text: str) -> str:
    path = root / name
    if path.is_file():
        return KEPT
    write(path, text)
    return PLACED


def replaceable(root: Path, name: str, text: str, update: bool) -> str:
    path = root / name
    if not path.is_file():
        write(path, text)
        return PLACED
    if path.read_text(encoding="utf-8") == text:
        return KEPT
    if not update:
        return DIFFERENT
    write(path, text)
    return REPLACED


def agent_settings(root: Path, update: bool) -> str:
    path = root / scaffold.SETTINGS_FILE
    if not path.is_file():
        write(path, scaffold.settings_text(scaffold.AGENT_SETTINGS))
        return PLACED
    current = path.read_text(encoding="utf-8")
    if settings_match(current):
        return KEPT
    if not update:
        return DIFFERENT
    write(path, settings_merged(current))
    return REPLACED


def tables(root: Path) -> str:
    path = root / config.CONFIG_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise ConfigError(NO_CONFIG) from error
    try:
        data = boundary.toml_table(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(
            f"{config.CONFIG_FILE} を読めない: {error}。直し方: 示された行の TOML の書き方を直す"
        ) from error
    tool = boundary.table(data.get("tool")) or {}
    assigned = boundary.table((boundary.table(tool.get("mad")) or {}).get("languages")) or {}
    places = tuple(place for place, language in assigned.items() if language == PYTHON and place.endswith("/"))
    tables = (("pytest", scaffold.table_for_tests(places)), ("mad", scaffold.MAD_TABLE))
    missing = [block for key, block in tables if key not in tool]
    if not missing:
        return KEPT
    write(path, "\n".join((text.rstrip("\n"), "", *missing)) if text.strip() else "\n".join(missing))
    return ADDED


def plugin_enabled(root: Path) -> bool:
    path = root / scaffold.SETTINGS_FILE
    table = settings_table(path.read_text(encoding="utf-8")) if path.is_file() else None
    enabled = boundary.table((table or {}).get(ENABLED)) or {}
    return enabled.get(scaffold.PLUGIN) is True


def remaining(root: Path) -> list[str]:
    steps: list[str] = []
    if not (Path(gitio.git_dir(root)) / "hooks" / "pre-commit").is_file():
        steps.append("uv run prek install(commit の前の検査を git に入れる。clone のたびに要る)")
    if not plugin_enabled(root):
        steps.append(f"claude plugin marketplace add {scaffold.REPOSITORY} --scope project")
        steps.append(
            f"claude plugin install {scaffold.PLUGIN} --scope project"
            "(エージェントの hook を入れる。clone した人ごとに要る)"
        )
    return steps


def run(root: Path, update: bool) -> Report:
    found = {
        config.CONFIG_FILE: tables(root),
        scaffold.HOOK_CONFIG_FILE: replaceable(root, scaffold.HOOK_CONFIG_FILE, scaffold.HOOK_CONFIG, update),
        scaffold.WORKFLOW_FILE: replaceable(root, scaffold.WORKFLOW_FILE, scaffold.workflow(), update),
        scaffold.SETTINGS_FILE: agent_settings(root, update),
        scaffold.INSTRUCTION_FILE: starter(root, scaffold.INSTRUCTION_FILE, scaffold.INSTRUCTIONS),
        scaffold.IGNORE_FILE: starter(root, scaffold.IGNORE_FILE, scaffold.IGNORE),
        ledger.LEDGER_FILE: starter(root, ledger.LEDGER_FILE, ""),
    }
    lines = [f"{status} {name}" for name, status in found.items()]
    different = DIFFERENT in found.values()
    if different:
        lines.append(HOW_TO_UPDATE)
    if found[scaffold.WORKFLOW_FILE] in CHANGING:
        lines.append(HOW_TO_RUN_CI)
    if CHANGING & set(found.values()):
        lines.append(HOW_TO_COMMIT)
    steps = remaining(root)
    if steps:
        lines.append("残りの手順:")
        lines.extend(f"    {step}" for step in steps)
    return Report(1 if different else 0, tuple(lines))
