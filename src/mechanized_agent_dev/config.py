import tomllib
from pathlib import Path

from mechanized_agent_dev import boundary, scope
from mechanized_agent_dev.model import Config, ConfigError

CONFIG_FILE = "pyproject.toml"
KEYS = frozenset({"language", "languages", "unchecked", "protected", "reviewer", "handoff_tokens"})
EXAMPLE = '例: [tool.mad] の下に language = "python" と protected = ["uv.lock"]'
LANGUAGES_EXAMPLE = '例: languages = { "core/" = "python", "tools/build.py" = "python" } と unchecked = ["engines/"]'


def places(
    language: str | None, languages: object, unchecked: object
) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    table = boundary.table({} if languages is None else languages)
    if table is None or not all(isinstance(name, str) and name for name in table.values()):
        raise ConfigError(
            f"[tool.mad] の languages の形が違う。直し方: 場所から言語の名前への表で書く。{LANGUAGES_EXAMPLE}"
        )
    outside = boundary.strings([] if unchecked is None else unchecked)
    if outside is None:
        raise ConfigError(
            f"[tool.mad] の unchecked の形が違う。直し方: 空でない文字列の配列で書く。{LANGUAGES_EXAMPLE}"
        )
    if language is not None and table:
        raise ConfigError(
            "[tool.mad] に language と languages の両方がある。"
            f"直し方: 全体が1つの言語なら language だけを、場所ごとに分けるなら languages だけを書く。{LANGUAGES_EXAMPLE}"
        )
    for entry in (*table, *outside):
        problem = scope.entry_problem(entry)
        if problem is not None:
            raise ConfigError(f"[tool.mad] の languages か unchecked の{problem}")
    both = sorted(set(table) & set(outside))
    if both or len(set(outside)) != len(outside):
        raise ConfigError(
            f"[tool.mad] の languages と unchecked に、同じ場所が2回ある: {', '.join(both or outside)}。"
            "直し方: 1つの場所は、言語に割り当てるか、検査の外に置くかの片方だけに1回書く"
        )
    return tuple((entry, str(name)) for entry, name in table.items()), outside


def load(root: Path) -> Config:
    path = root / CONFIG_FILE
    try:
        data = boundary.toml_table(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ConfigError(
            f"{CONFIG_FILE} が無い。直し方: リポジトリのルートに {CONFIG_FILE} を置き、[tool.mad] の表を書く"
        ) from error
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{CONFIG_FILE} を読めない: {error}。直し方: 示された行の TOML の書き方を直す") from error
    tool = boundary.table(data.get("tool")) or {}
    table = boundary.table(tool.get("mad"))
    if table is None:
        raise ConfigError(f"{CONFIG_FILE} に [tool.mad] が無い。直し方: [tool.mad] に language と protected を書く")
    unknown = sorted(set(table) - KEYS)
    if unknown:
        raise ConfigError(
            f"[tool.mad] に知らないキーがある: {', '.join(unknown)}。"
            f"直し方: このキーを消す。使えるキーは {', '.join(sorted(KEYS))}"
        )
    language = table.get("language")
    if language is not None and not isinstance(language, str):
        raise ConfigError(f"[tool.mad] の language が文字列でない。直し方: 文字列で書く。{EXAMPLE}")
    protected = boundary.strings(table.get("protected", []))
    if protected is None:
        raise ConfigError(f"[tool.mad] の protected の形が違う。直し方: 空でない文字列の配列で書く。{EXAMPLE}")
    reviewer = table.get("reviewer", True)
    if not isinstance(reviewer, bool):
        raise ConfigError(f"[tool.mad] の reviewer が真偽値でない。直し方: true か false で書く。{EXAMPLE}")
    handoff = table.get("handoff_tokens", Config.handoff_tokens)
    if not isinstance(handoff, int) or isinstance(handoff, bool) or handoff <= 0:
        raise ConfigError(
            "[tool.mad] の handoff_tokens が正の整数でない。"
            "直し方: 区切りを求める文脈の大きさを、トークンの数で書く(例: handoff_tokens = 400000)"
        )
    languages, unchecked = places(language, table.get("languages"), table.get("unchecked"))
    return Config(
        language=language,
        protected=(CONFIG_FILE, *protected),
        reviewer=reviewer,
        handoff_tokens=handoff,
        languages=languages,
        unchecked=unchecked,
    )
