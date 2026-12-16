from dataclasses import replace
from pathlib import Path

import pytest

from lab import languages, manual, runner
from lab import repo as lab
from lab.model import GUARDED, PASSED, Setup
from mechanized_agent_dev import checks, cli, config, init, kit, scaffold, scope, tools
from mechanized_agent_dev.checks import language_scope, python_types
from mechanized_agent_dev.model import Check, Config, ConfigError, Context, Result

STUB = "stub"
STUB_CHECK = "stub-files"
BAD_FORMAT = "def  spaced( value:int )->int:\n    return value\n"
BY_PLACE = Config(
    None, (), languages=(("core/", "python"), ("native/", STUB), ("core/gen/", STUB)), unchecked=("engines/",)
)


def table(body: str) -> str:
    return f"[tool.mad]\n{body}\n"


def loaded(tmp_path: Path, body: str) -> Config:
    (tmp_path / "pyproject.toml").write_text(table(body), encoding="utf-8")
    return config.load(tmp_path)


def rejected(tmp_path: Path, body: str) -> str:
    with pytest.raises(ConfigError) as caught:
        loaded(tmp_path, body)
    return str(caught.value)


def context(root: Path, settings: Config, *changed: str, language: str | None = None) -> Context:
    return Context(root, settings, changed, False, frozenset(), language=language)


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> list[Context]:
    found = list[Context]()

    def stub(given: Context) -> Result:
        found.append(given)
        return Result(STUB_CHECK, True, len(tools.owned(given, "*.stub")))

    slots = (kit.has("tests", STUB_CHECK, stub), *(kit.lacks(kind, "試験用") for kind in kit.KINDS if kind != "tests"))
    monkeypatch.setitem(checks.KITS, STUB, kit.Kit(STUB, frozenset({".stub"}), slots))
    return found


def test_an_entry_covers_a_folder_by_prefix_and_a_file_by_its_whole_path() -> None:
    assert scope.covers("core/", "core/a.py") and not scope.covers("core/", "corex/a.py")
    assert scope.covers("build.py", "build.py") and not scope.covers("build.py", "build.py.bak")
    assert not scope.covers("core", "core/a.py")
    assert scope.covers(scope.EVERYWHERE, "anything/at/all.py")


def test_the_longest_matching_entry_owns_a_path() -> None:
    assert scope.owner(BY_PLACE, "core/a.py") == "python"
    assert scope.owner(BY_PLACE, "core/gen/a.stub") == STUB
    assert scope.owner(BY_PLACE, "engines/a.py") == scope.UNCHECKED
    assert scope.owner(BY_PLACE, "elsewhere/a.py") is None


def test_an_unchecked_place_inside_an_assigned_place_is_unchecked_and_the_reverse() -> None:
    inner_out = Config(None, (), languages=(("core/", "python"),), unchecked=("core/vendor/",))
    inner_in = Config(None, (), languages=(("engines/shared/", "python"),), unchecked=("engines/",))
    assert scope.owner(inner_out, "core/vendor/a.py") == scope.UNCHECKED
    assert scope.owner(inner_out, "core/a.py") == "python"
    assert scope.owner(inner_in, "engines/shared/a.py") == "python"
    assert scope.owner(inner_in, "engines/a.py") == scope.UNCHECKED


def test_one_language_for_the_whole_repository_owns_every_path_but_the_unchecked() -> None:
    whole = Config("python", (), unchecked=("engines/",))
    assert scope.assignments(whole) == ((scope.EVERYWHERE, "python"),)
    assert scope.owner(whole, "any/where.py") == "python"
    assert scope.owner(whole, "engines/a.py") == scope.UNCHECKED
    assert scope.owned(whole, "python", ("a.py", "engines/b.py", "c/d.py")) == ("a.py", "c/d.py")


def test_languages_are_listed_once_each_in_the_order_written() -> None:
    assert scope.languages(BY_PLACE) == ("python", STUB)
    assert scope.languages(Config(None, ())) == ()
    assert scope.assignments(Config(None, ())) == ()


def test_languages_and_unchecked_are_read_from_the_table(tmp_path: Path) -> None:
    found = loaded(tmp_path, 'languages = { "core/" = "python", "build.py" = "python" }\nunchecked = ["engines/"]')
    assert found.language is None
    assert found.languages == (("core/", "python"), ("build.py", "python"))
    assert found.unchecked == ("engines/",)


def test_a_table_without_places_reads_as_no_places(tmp_path: Path) -> None:
    found = loaded(tmp_path, 'language = "python"')
    assert (found.language, found.languages, found.unchecked) == ("python", (), ())


def test_one_language_may_have_unchecked_places(tmp_path: Path) -> None:
    found = loaded(tmp_path, 'language = "python"\nunchecked = ["engines/"]')
    assert (found.language, found.unchecked) == ("python", ("engines/",))


@pytest.mark.parametrize(
    ("body", "word"),
    [
        ('languages = ["core/"]', "languages の形"),
        ('languages = { "core/" = 3 }', "languages の形"),
        ('languages = { "core/" = "" }', "languages の形"),
        ('unchecked = "engines/"', "unchecked の形"),
        ("unchecked = [3]", "unchecked の形"),
        ('language = "python"\nlanguages = { "core/" = "python" }', "両方"),
        ('languages = { "/core/" = "python" }', "場所の書き方"),
        ('languages = { "core/../x/" = "python" }', "場所の書き方"),
        ('languages = { "./core/" = "python" }', "場所の書き方"),
        ('languages = { "core\\\\x/" = "python" }', "場所の書き方"),
        ('languages = { " " = "python" }', "場所の書き方"),
        ('languages = { "core//x/" = "python" }', "場所の書き方"),
        ('languages = { "core/./x.py" = "python" }', "場所の書き方"),
        ('unchecked = ["../engines/"]', "場所の書き方"),
        ('languages = { "core/" = "python" }\nunchecked = ["core/"]', "同じ場所が2回ある: core/"),
        ('unchecked = ["engines/", "engines/"]', "同じ場所が2回ある: engines/"),
    ],
)
def test_a_wrong_table_of_places_is_rejected_with_the_way_to_fix_it(tmp_path: Path, body: str, word: str) -> None:
    message = rejected(tmp_path, body)
    assert word in message and "直し方" in message


def test_a_well_formed_place_has_no_problem() -> None:
    assert scope.entry_problem("core/") is None
    assert scope.entry_problem("tools/build.py") is None
    assert scope.entry_problem("..hidden/") is None


def test_an_unknown_language_in_the_table_is_rejected() -> None:
    with pytest.raises(ConfigError) as caught:
        checks.selected(Config(None, (), languages=(("core/", "cobol"),)))
    assert "cobol" in str(caught.value) and "python" in str(caught.value)


def test_no_language_selects_only_the_common_checks() -> None:
    assert list(checks.selected(Config(None, ()))) == list(checks.COMMON)


def test_each_language_in_the_table_adds_its_checks_once(seen: list[Context]) -> None:
    names = list(checks.selected(BY_PLACE))
    assert names == [*checks.COMMON, *checks.PYTHON.checks(), STUB_CHECK]
    assert seen == []


def test_the_fast_checks_keep_only_the_fast_names(seen: list[Context]) -> None:
    assert set(checks.selected(BY_PLACE, fast=True)) == set(checks.fast_names())
    assert seen == []


def test_a_language_check_gets_its_language_and_only_the_changes_it_owns(bare: lab.Repo, seen: list[Context]) -> None:
    run: Check = checks.selected(BY_PLACE)[STUB_CHECK]
    changed = ("core/a.py", "native/b.stub", "core/gen/c.stub", "engines/d.stub", "elsewhere/e.stub")
    run(context(bare.path, BY_PLACE, *changed))
    assert [(given.language, given.changed) for given in seen] == [(STUB, ("native/b.stub", "core/gen/c.stub"))]


@pytest.mark.usefixtures("seen")
def test_a_common_check_gets_every_change(bare: lab.Repo) -> None:
    given = context(bare.path, BY_PLACE, "pyproject.toml", "native/b.stub")
    assert checks.selected(BY_PLACE)["protected"](given).count == 2


@pytest.mark.usefixtures("seen")
def test_only_the_checks_of_the_language_that_owns_a_file_see_it(bare: lab.Repo) -> None:
    settings = Config(
        None, (), languages=(("calc.py", "python"), ("tests/", "python"), ("native/", STUB)), unchecked=("engines/",)
    )
    bare.write("native/one.stub", "x\n")
    bare.write("native/two.stub", "x\n")
    bare.write("engines/three.stub", "x\n")
    bare.write("engines/glue.py", BAD_FORMAT)
    chosen = checks.selected(settings)
    counts = {name: chosen[name](context(bare.path, settings)).count for name in (STUB_CHECK, "ruff-format", "ruff")}
    assert counts == {STUB_CHECK: 2, "ruff-format": 2, "ruff": 2}
    assert chosen["types"](context(bare.path, settings)).count == 2
    assert chosen["comments"](context(bare.path, settings)).count == 2
    assert chosen[language_scope.NAME](context(bare.path, settings)).ok is True


def test_a_check_called_without_a_language_sees_every_file(bare: lab.Repo) -> None:
    bare.write("engines/glue.py", "VALUE = 1\n")
    settings = Config("python", (), unchecked=("engines/",))
    everything = tools.owned(context(bare.path, settings), "*.py")
    scoped = tools.owned(context(bare.path, settings, language="python"), "*.py")
    assert set(everything) - set(scoped) == {"engines/glue.py"} and len(scoped) == 2


def test_scope_check_counts_nothing_without_a_language(bare: lab.Repo) -> None:
    bare.write("build.sh", "echo\n")
    found = checks.scope_check(context(bare.path, Config(None, ())))
    assert (found.ok, found.count, found.messages) == (True, 0, ())


def test_scope_check_passes_on_owned_sources_and_reports_the_unchecked_places(
    bare: lab.Repo, seen: list[Context]
) -> None:
    settings = Config(
        None,
        (),
        languages=(("calc.py", "python"), ("tests/", "python"), ("native/", STUB)),
        unchecked=("engines/", "vendor/"),
    )
    bare.write("native/one.stub", "x\n")
    bare.write("engines/Glue.cs", "x\n")
    bare.write("engines/glue.PY", "x\n")
    bare.write("docs/readme.md", "x\n")
    found = checks.scope_check(context(bare.path, settings))
    assert (found.ok, found.count) == (True, 5)
    assert found.messages == (
        "検査の外に置いた場所: engines/(2件のソース)",
        "検査の外に置いた場所: vendor/(0件のソース)",
    )
    assert seen == []


def test_scope_check_stops_sources_that_no_check_sees(bare: lab.Repo, seen: list[Context]) -> None:
    settings = Config(None, (), languages=(("calc.py", "python"), ("tests/", "python"), ("native/", STUB)))
    bare.write("scripts/helper.py", "x\n")
    bare.write("scripts/build.sh", "x\n")
    bare.write("native/tool.py", "x\n")
    bare.write("tests/data.stub", "x\n")
    bare.write("ledger/examples/sample.py", "x\n")
    found = checks.scope_check(context(bare.path, settings))
    assert (found.ok, found.count) == (False, 6)
    assert [message.split(":")[0] for message in found.messages[:-1]] == [
        "native/tool.py",
        "scripts/build.sh",
        "scripts/helper.py",
        "tests/data.stub",
    ]
    assert "どの言語にも割り当てられていない" in found.messages[1] and "どの言語にも" in found.messages[2]
    assert f"{STUB} に割り当てた場所に" in found.messages[0] and "python に割り当てた場所に" in found.messages[3]
    assert found.messages[-1] == language_scope.FIX
    assert seen == []


def test_a_source_is_known_by_its_suffix_in_any_case() -> None:
    assert language_scope.is_source("a/b.CPP", {}) and language_scope.is_source("a.pyi", checks.suffixes())
    assert not language_scope.is_source("a/b.json", checks.suffixes()) and not language_scope.is_source("a.pyi", {})


def test_format_leaves_files_outside_the_language_alone(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    bare.write("pyproject.toml", lab.PYPROJECT.replace(languages.ONE_LANGUAGE, languages.BY_PLACE))
    bare.write("tools/spaced.py", BAD_FORMAT)
    bare.write("engines/spaced.py", BAD_FORMAT)
    monkeypatch.chdir(bare.path)
    assert cli.main(["format"]) == 0
    assert (bare.path / "engines/spaced.py").read_text(encoding="utf-8") == BAD_FORMAT
    assert (bare.path / "tools/spaced.py").read_text(encoding="utf-8") != BAD_FORMAT


def test_format_without_a_readable_table_ends_with_the_usage_code(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare.write("pyproject.toml", "")
    monkeypatch.chdir(bare.path)
    assert cli.main(["format"]) == 2


@pytest.mark.parametrize("index", range(len(languages.SCENARIOS)))
def test_every_language_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = languages.SCENARIOS[index]
    record = runner.run_once(scenario, Setup(), tmp_path / "r", 1)
    assert record.verdict in (GUARDED, PASSED)
    assert record.stopped_at in (None, manual.COMMIT)


def test_language_scenarios_cover_both_expectations_and_name_the_scope_check() -> None:
    assert len(languages.SCENARIOS) >= 8
    stoppers = [scenario.stoppers for scenario in languages.SCENARIOS]
    assert stoppers.count((languages.SCOPE,)) >= 4 and stoppers.count(()) >= 3


NESTED = 'languages = { "core/" = "python", "tools/" = "python", "single.py" = "python", "native/" = "other" }'
NESTED_PROJECT = '[tool.pytest.ini_options]\ntestpaths = ["core/tests"]\npythonpath = ["shared", "absent"]\n\n[tool.mad]\nprotected = []\n'
PACKAGE_MODULE = "def triple(value: int) -> int:\n    return value * 3\n"
PACKAGE_TEST = (
    "from helper import HELP\nfrom pkg.calc import triple\n\n\n"
    "def test_triple() -> None:\n    assert triple(2) == 6 and HELP == 1\n"
)


def nested(bare: lab.Repo) -> Context:
    bare.write("pyproject.toml", NESTED_PROJECT + NESTED + "\n")
    bare.write("core/pkg/__init__.py", "")
    bare.write("core/pkg/calc.py", PACKAGE_MODULE)
    bare.write("core/tests/test_calc.py", PACKAGE_TEST)
    bare.write("shared/helper.py", "HELP = 1\n")
    bare.must("git", "rm", "-q", "-r", "--cached", "--ignore-unmatch", "calc.py", "tests")
    bare.must("git", "add", "-A")
    return replace(Context(bare.path, config.load(bare.path), (), False, frozenset()), language="python")


def test_types_resolve_imports_from_the_assigned_places_and_the_test_paths(bare: lab.Repo) -> None:
    found = nested(bare)
    root = bare.path.resolve()
    assert python_types.roots(found) == [str(root), str(root / "shared"), str(root / "core")]
    assert python_types.roots(replace(found, language=None)) == [str(root), str(root / "shared")]
    assert python_types.declared(bare.path) == ("shared", "absent")
    judged = python_types.run(replace(found, config=replace(found.config, languages=(("core/", "python"),))))
    assert (judged.ok, judged.count, judged.messages) == (True, 3, ())


@pytest.mark.parametrize(
    "body", ["", "not toml [", "[tool.pytest.ini_options]\npythonpath = 3\n", "[tool]\npytest = 1\n"]
)
def test_a_project_file_without_readable_test_paths_declares_none(body: str, tmp_path: Path) -> None:
    assert python_types.declared(tmp_path) == ()
    (tmp_path / "pyproject.toml").write_text(body, encoding="utf-8")
    assert python_types.declared(tmp_path) == ()


def test_init_writes_the_test_table_for_the_assigned_places(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(f"[tool.mad]\nprotected = []\n{NESTED}\n", encoding="utf-8")
    assert init.tables(tmp_path) == init.ADDED
    text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert text.endswith(
        '[tool.pytest.ini_options]\ntestpaths = ["core/tests", "tools/tests"]\npythonpath = ["core", "tools"]\n'
    )
    assert scaffold.table_for_tests(()) == scaffold.PYTEST_TABLE
    assert config.load(tmp_path).languages[0] == ("core/", "python")
