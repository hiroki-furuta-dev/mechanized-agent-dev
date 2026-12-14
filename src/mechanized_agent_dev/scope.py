from mechanized_agent_dev.model import Config

EVERYWHERE = ""
UNCHECKED = "unchecked"


def covers(entry: str, path: str) -> bool:
    if entry == EVERYWHERE:
        return True
    return path.startswith(entry) if entry.endswith("/") else path == entry


def assignments(config: Config) -> tuple[tuple[str, str], ...]:
    if config.language is not None:
        return ((EVERYWHERE, config.language), *config.languages)
    return config.languages


def languages(config: Config) -> tuple[str, ...]:
    return tuple(dict.fromkeys(language for _, language in assignments(config)))


def owner(config: Config, path: str) -> str | None:
    claims = (*assignments(config), *((entry, UNCHECKED) for entry in config.unchecked))
    matching = [(len(entry), name) for entry, name in claims if covers(entry, path)]
    return max(matching)[1] if matching else None


def owned(config: Config, language: str, paths: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(path for path in paths if owner(config, path) == language)


def entry_problem(entry: str) -> str | None:
    parts = entry.removesuffix("/").split("/")
    if not entry.strip() or "\\" in entry or any(part in ("", ".", "..") for part in parts):
        return (
            f"場所の書き方が違う: {entry!r}。"
            "直し方: リポジトリのルートからの相対パスで書く。フォルダは / で終え、ファイルはそのまま書く(例: core/、tools/build.py)"
        )
    return None
