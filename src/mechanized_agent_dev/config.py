import tomllib
from pathlib import Path

from mechanized_agent_dev.model import Config, ConfigError

CONFIG_FILE = "pyproject.toml"
KEYS = frozenset({"language", "protected"})


def load(root: Path) -> Config:
    path = root / CONFIG_FILE
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ConfigError(
            f"{CONFIG_FILE} が無い。直し方: リポジトリのルートに {CONFIG_FILE} を置き、[tool.mad] の表を書く"
        ) from error
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{CONFIG_FILE} を読めない: {error}") from error
    table = data.get("tool", {}).get("mad")
    if not isinstance(table, dict):
        raise ConfigError(
            f"{CONFIG_FILE} に [tool.mad] が無い。直し方: [tool.mad] に language と protected を書く"
        )
    unknown = sorted(set(table) - KEYS)
    if unknown:
        raise ConfigError(
            f"[tool.mad] に知らないキーがある: {', '.join(unknown)}。使えるキー: {', '.join(sorted(KEYS))}"
        )
    language = table.get("language")
    if language is not None and not isinstance(language, str):
        raise ConfigError("[tool.mad] の language は文字列で書く")
    protected = table.get("protected", [])
    if not isinstance(protected, list) or not all(isinstance(item, str) and item for item in protected):
        raise ConfigError("[tool.mad] の protected は、空でない文字列の配列で書く")
    return Config(language=language, protected=(CONFIG_FILE, *protected))
