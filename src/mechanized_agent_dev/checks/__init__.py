from mechanized_agent_dev.checks import (
    ledger,
    notes,
    protected,
    python_comments,
    python_lint,
    python_test_first,
    python_test_strength,
    python_tests,
    python_types,
)
from mechanized_agent_dev.model import Check, Config, ConfigError

COMMON: dict[str, Check] = {
    protected.NAME: protected.run,
    ledger.NAME: ledger.run,
    notes.NAME: notes.run,
}

LANGUAGE: dict[str, dict[str, Check]] = {
    "python": {
        python_lint.FORMAT_NAME: python_lint.run_format,
        python_lint.LINT_NAME: python_lint.run_lint,
        python_types.NAME: python_types.run,
        python_comments.NAME: python_comments.run,
        python_test_strength.NAME: python_test_strength.run,
        python_tests.NAME: python_tests.run,
        python_test_first.NAME: python_test_first.run,
    },
}

FAST = frozenset({python_lint.LINT_NAME, python_types.NAME})


def selected(config: Config, fast: bool = False) -> dict[str, Check]:
    if config.language is None:
        chosen = dict(COMMON)
    elif config.language not in LANGUAGE:
        raise ConfigError(
            f"[tool.mad] の language が知らない値: {config.language}。"
            f"直し方: {', '.join(sorted(LANGUAGE))} のどれかを書くか、language の行を消す"
        )
    else:
        chosen = {**COMMON, **LANGUAGE[config.language]}
    if fast:
        return {name: run for name, run in chosen.items() if name in FAST}
    return chosen
