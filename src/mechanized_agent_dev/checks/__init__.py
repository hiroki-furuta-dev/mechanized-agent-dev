from dataclasses import replace
from pathlib import Path

from mechanized_agent_dev import cpp, csharp, kit, parts, project, scope
from mechanized_agent_dev.checks import (
    agent_settings,
    cpp_build,
    cpp_comments,
    cpp_mutation,
    cpp_test_first,
    cpp_test_guards,
    csharp_build,
    csharp_comments,
    csharp_mutation,
    csharp_test_first,
    csharp_test_guards,
    glossary,
    language_scope,
    ledger,
    lesson_format,
    notes,
    protected,
    python_comments,
    python_lint,
    python_mutation,
    python_test_first,
    python_test_parts,
    python_test_settings,
    python_test_strength,
    python_tests,
    python_types,
    remote_results,
    secrets,
)
from mechanized_agent_dev.model import Check, Config, ConfigError, Context, Part, Result

PYTHON = kit.Kit(
    "python",
    frozenset({".py", ".pyi"}),
    (
        kit.has("format", python_lint.FORMAT_NAME, python_lint.run_format),
        kit.has("lint", python_lint.LINT_NAME, python_lint.run_lint, fast=True),
        kit.has("types", python_types.NAME, python_types.run, fast=True),
        kit.has("comments", python_comments.NAME, python_comments.run),
        kit.has("test-strength", python_test_strength.NAME, python_test_strength.run),
        kit.has("test-settings", python_test_settings.NAME, python_test_settings.run),
        kit.has("tests", python_tests.NAME, python_tests.run),
        kit.has("test-first", python_test_first.NAME, python_test_first.run),
        kit.has("mutation", python_mutation.NAME, python_mutation.run),
    ),
)

CPP = kit.Kit(
    "cpp",
    cpp.SUFFIXES,
    (
        kit.has("format", cpp_build.FORMAT_NAME, cpp_build.run_format),
        kit.has("lint", cpp_build.LINT_NAME, cpp_build.run_lint),
        kit.has("types", cpp_build.BUILD_NAME, cpp_build.run_build),
        kit.has("comments", cpp_comments.NAME, cpp_comments.run),
        kit.has("tests", cpp_build.TESTS_NAME, cpp_build.run_tests),
        kit.has("test-settings", cpp_test_guards.SETTINGS_NAME, cpp_test_guards.run_settings),
        kit.has("test-strength", cpp_test_guards.STRENGTH_NAME, cpp_test_guards.run_strength),
        kit.has("test-first", cpp_test_first.NAME, cpp_test_first.run),
        kit.has("mutation", cpp_mutation.NAME, cpp_mutation.run),
    ),
)

CSHARP = kit.Kit(
    "csharp",
    csharp.SUFFIXES,
    (
        kit.has("format", csharp_build.FORMAT_NAME, csharp_build.run_format),
        kit.has("lint", csharp_build.LINT_NAME, csharp_build.run_lint),
        kit.has("types", csharp_build.TYPES_NAME, csharp_build.run_types),
        kit.has("comments", csharp_comments.NAME, csharp_comments.run),
        kit.has("tests", csharp_build.TESTS_NAME, csharp_build.run_tests),
        kit.has("test-settings", csharp_test_guards.SETTINGS_NAME, csharp_test_guards.run_settings),
        kit.has("test-strength", csharp_test_guards.STRENGTH_NAME, csharp_test_guards.run_strength),
        kit.has("test-first", csharp_test_first.NAME, csharp_test_first.run),
        kit.has("mutation", csharp_mutation.NAME, csharp_mutation.run),
    ),
)

KITS: dict[str, kit.Kit] = {PYTHON.language: PYTHON, CPP.language: CPP, CSHARP.language: CSHARP}


def suffixes() -> dict[str, frozenset[str]]:
    return {language: found.suffixes for language, found in KITS.items()}


def fast_suffixes() -> frozenset[str]:
    return frozenset(suffix for found in KITS.values() if found.fast() for suffix in found.suffixes)


def fast_names() -> frozenset[str]:
    return frozenset(name for found in KITS.values() for name in found.fast())


def scope_check(context: Context) -> Result:
    return language_scope.run(context, suffixes())


COMMON: dict[str, Check] = {
    protected.NAME: protected.run,
    ledger.NAME: ledger.run,
    notes.NAME: notes.run,
    agent_settings.NAME: agent_settings.run,
    lesson_format.NAME: lesson_format.run,
    language_scope.NAME: scope_check,
    remote_results.NAME: remote_results.run,
    secrets.NAME: secrets.run,
    glossary.NAME: glossary.run,
}

EMPTY = (
    "実行した検査が0件だった。直し方: 検査の対象(テスト、変更したファイル)がある状態で実行する。"
    "テストが無いなら tests/ に足す"
)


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
    used = dict[str, kit.Kit]()
    for language in scope.languages(config):
        if language not in KITS:
            raise ConfigError(
                f"[tool.mad] の language か languages に知らない言語がある: {language}。"
                f"直し方: {', '.join(sorted(KITS))} のどれかを書くか、その行を消す"
            )
        used[language] = KITS[language]
    broken = (*(problem for found in used.values() for problem in kit.problems(found)), *kit.clashes(used, COMMON))
    if broken:
        raise ConfigError("言語の一式が約束に合わない: " + " / ".join(broken) + "。" + kit.HOW_TO_FILL)
    for language, found in used.items():
        chosen.update({name: scoped(language, run) for name, run in found.checks().items()})
    if fast:
        names = fast_names()
        return {name: run for name, run in chosen.items() if name in names}
    return chosen if root is None else with_project(chosen, root)


def parted(chosen: dict[str, Check], part: Part) -> dict[str, Check]:
    late = {slot.name for found in KITS.values() for slot in found.slots if slot.kind == "mutation"}
    if part.joining:
        joined = {parts.NAME: python_test_parts.join} if python_tests.NAME in chosen else {}
        wanted = late if part.index == 0 else {python_mutation.NAME}
        return {**joined, **{name: run for name, run in chosen.items() if name in wanted}}
    divided = {python_tests.NAME: python_test_parts.run} if python_tests.NAME in chosen else {}
    if part.index == 0:
        return {name: divided.get(name, run) for name, run in chosen.items() if name not in late}
    return divided
