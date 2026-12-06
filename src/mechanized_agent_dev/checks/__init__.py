from mechanized_agent_dev.checks import ledger, protected, python_tests
from mechanized_agent_dev.model import Check, Config, ConfigError

COMMON: dict[str, Check] = {
    protected.NAME: protected.run,
    ledger.NAME: ledger.run,
}

LANGUAGE: dict[str, dict[str, Check]] = {
    "python": {
        python_tests.NAME: python_tests.run,
    },
}


def selected(config: Config) -> dict[str, Check]:
    if config.language is None:
        return dict(COMMON)
    if config.language not in LANGUAGE:
        raise ConfigError(
            f"[tool.mad] の language が知らない値: {config.language}。使える値: {', '.join(sorted(LANGUAGE))}"
        )
    return {**COMMON, **LANGUAGE[config.language]}
