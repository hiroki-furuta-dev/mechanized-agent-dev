from dataclasses import replace
from pathlib import Path

from mechanized_agent_dev import project, scope
from mechanized_agent_dev.checks import (
    agent_settings,
    language_scope,
    ledger,
    lesson_format,
    notes,
    protected,
    python_comments,
    python_lint,
    python_mutation,
    python_test_first,
    python_test_settings,
    python_test_strength,
    python_tests,
    python_types,
)
from mechanized_agent_dev.model import Check, Config, ConfigError, Context, Result

COMMON: dict[str, Check] = {
    protected.NAME: protected.run,
    ledger.NAME: ledger.run,
    notes.NAME: notes.run,
    agent_settings.NAME: agent_settings.run,
    lesson_format.NAME: lesson_format.run,
    language_scope.NAME: language_scope.run,
}

LANGUAGE: dict[str, dict[str, Check]] = {
    "python": {
        python_lint.FORMAT_NAME: python_lint.run_format,
        python_lint.LINT_NAME: python_lint.run_lint,
        python_types.NAME: python_types.run,
        python_comments.NAME: python_comments.run,
        python_test_strength.NAME: python_test_strength.run,
        python_test_settings.NAME: python_test_settings.run,
        python_tests.NAME: python_tests.run,
        python_test_first.NAME: python_test_first.run,
        python_mutation.NAME: python_mutation.run,
    },
}

EMPTY = (
    "実行した検査が0件だった。直し方: 検査の対象(テスト、変更したファイル)がある状態で実行する。"
    "テストが無いなら tests/ に足す"
)
FAST = frozenset({python_lint.LINT_NAME, python_types.NAME})


def with_project(chosen: dict[str, Check], root: Path) -> dict[str, Check]:
    found = project.scripts(root)
    clash = sorted(set(found) & set(chosen))
    if clash:
        raise ConfigError(
            f"{project.DIRECTORY} の検査の名前が、既にある検査と重なる: {', '.join(clash)}。直し方: ファイルの名前を変える"
        )
    return {**chosen, **{name: project.check(name, script) for name, script in found.items()}}


def scoped(language: str, run: Check) -> Check:
    def inner(context: Context) -> Result:
        changed = scope.owned(context.config, language, context.changed)
        return run(replace(context, language=language, changed=changed))

    return inner


def selected(config: Config, fast: bool = False, root: Path | None = None) -> dict[str, Check]:
    chosen = dict(COMMON)
    for language in scope.languages(config):
        if language not in LANGUAGE:
            raise ConfigError(
                f"[tool.mad] の language か languages に知らない言語がある: {language}。"
                f"直し方: {', '.join(sorted(LANGUAGE))} のどれかを書くか、その行を消す"
            )
        chosen.update({name: scoped(language, run) for name, run in LANGUAGE[language].items()})
    if fast:
        return {name: run for name, run in chosen.items() if name in FAST}
    return chosen if root is None else with_project(chosen, root)
