from dataclasses import replace
from pathlib import Path

import pytest

from lab import cpp, csharp, handoff, hooks, install, languages, ledger, lessons, manual, mutation, population, stop
from lab import repo as lab
from mechanized_agent_dev import checks, cli, kit
from mechanized_agent_dev import hooks as entry_hooks
from mechanized_agent_dev.checks import language_scope
from mechanized_agent_dev.model import Config, ConfigError, Context, Result

OTHER = "other"
OTHER_CHECK = "other-build"


def passing(_context: Context) -> Result:
    return Result(OTHER_CHECK, True, 1)


def other(*slots: kit.Slot) -> kit.Kit:
    given = {slot.kind for slot in slots}
    rest = tuple(kit.lacks(kind, "道具が無い") for kind in kit.KINDS if kind not in given)
    return kit.Kit(OTHER, frozenset({".oth"}), (*slots, *rest))


COMPLETE = other(kit.has("types", OTHER_CHECK, passing, fast=True))


def said(found: kit.Kit) -> str:
    return " / ".join(kit.problems(found))


def test_the_python_kit_fills_every_kind_with_a_check() -> None:
    assert kit.problems(checks.PYTHON) == ()
    assert {slot.kind for slot in checks.PYTHON.slots} == set(kit.KINDS)
    assert all(slot.name is not None and slot.run is not None for slot in checks.PYTHON.slots)
    assert checks.PYTHON.fast() == {"ruff", "types"}
    assert len(checks.PYTHON.checks()) == len(kit.KINDS) == 9


def test_a_kit_that_fills_every_kind_or_says_why_not_has_no_problem() -> None:
    assert kit.problems(COMPLETE) == ()
    assert list(COMPLETE.checks()) == [OTHER_CHECK] and COMPLETE.fast() == {OTHER_CHECK}
    assert kit.clashes({OTHER: COMPLETE, "python": checks.PYTHON}, checks.COMMON) == ()


def test_a_kind_left_out_or_written_twice_is_a_problem() -> None:
    without = replace(COMPLETE, slots=tuple(slot for slot in COMPLETE.slots if slot.kind != "mutation"))
    twice = replace(COMPLETE, slots=(*COMPLETE.slots, kit.lacks("lint", "道具が無い")))
    assert said(without) == f"{OTHER} の一式の mutation: この種類が書かれていない"
    assert said(twice) == f"{OTHER} の一式の lint: この種類が2回書かれている"


@pytest.mark.parametrize(
    ("slot", "word"),
    [
        (kit.Slot("speed", absent="x"), "知らない種類: speed"),
        (kit.Slot("lint", "a", passing, absent="x"), "lint: 検査と「無い」理由の両方がある"),
        (kit.Slot("lint", "a"), "lint: 検査の名前と関数の片方しか無い"),
        (kit.Slot("lint", None, passing), "lint: 検査の名前と関数の片方しか無い"),
        (kit.Slot("lint"), "lint: 検査が無いのに、無い理由が書かれていない"),
        (kit.Slot("lint", absent="  "), "lint: 検査が無いのに、無い理由が書かれていない"),
        (kit.Slot("lint", absent="x", fast=True), "lint: 無い検査に、速い検査の印が付いている"),
    ],
)
def test_a_slot_that_breaks_the_promise_is_a_problem(slot: kit.Slot, word: str) -> None:
    found = kit.problems(other(slot))
    assert f"{OTHER} の一式の {word}" in found
    assert len(found) == 1


def test_one_check_name_for_two_kinds_is_a_problem() -> None:
    found = other(kit.has("lint", OTHER_CHECK, passing), kit.has("types", OTHER_CHECK, passing))
    assert said(found) == f"{OTHER} の一式の {OTHER_CHECK}: 検査の名前が2回使われている"


@pytest.mark.parametrize(
    ("suffixes", "word"),
    [
        (frozenset[str](), "この言語のソースの拡張子が1つも書かれていない"),
        (frozenset({"oth"}), "拡張子は . で始まる小文字で書く: oth"),
        (frozenset({".Oth"}), "拡張子は . で始まる小文字で書く: .Oth"),
        (frozenset({"."}), "拡張子は . で始まる小文字で書く: ."),
    ],
)
def test_wrong_suffixes_are_a_problem(suffixes: frozenset[str], word: str) -> None:
    assert said(replace(COMPLETE, suffixes=suffixes)) == f"{OTHER} の一式の suffixes: {word}"


def test_kits_clash_on_a_shared_check_name_or_suffix_or_a_wrong_key() -> None:
    same_name = other(kit.has("types", "types", passing))
    same_suffix = replace(COMPLETE, suffixes=frozenset({".oth", ".py"}))
    assert kit.clashes({"python": checks.PYTHON, OTHER: same_name}, ()) == (
        f"検査の名前 types が、python の一式と {OTHER} の一式で重なる",
    )
    assert kit.clashes({OTHER: other(kit.has("types", "ledger", passing))}, checks.COMMON) == (
        f"検査の名前 ledger が、共通の検査と {OTHER} の一式で重なる",
    )
    assert kit.clashes({"python": checks.PYTHON, OTHER: same_suffix}, ()) == (
        f"拡張子 .py が、python と {OTHER} の一式で重なる",
    )
    assert kit.clashes({"renamed": COMPLETE}, ()) == (f"renamed として登録した一式の language が {OTHER} になっている",)


def test_the_table_names_each_kind_with_its_check_or_the_reason_it_is_absent() -> None:
    lines = kit.table(COMPLETE)
    assert len(lines) == len(kit.KINDS)
    assert lines[2] == f"  型かコンパイル(types): {OTHER_CHECK}(編集のたびに実行)"
    assert lines[0] == "  書式(format): 無い(道具が無い)"
    assert kit.table(checks.PYTHON)[0] == "  書式(format): ruff-format"
    assert kit.table(replace(COMPLETE, slots=COMPLETE.slots[1:]))[2] == "  型かコンパイル(types): 書かれていない"


def test_a_registered_kit_is_all_a_new_language_needs(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "KITS", {"python": checks.PYTHON, OTHER: COMPLETE})
    settings = Config(None, (), languages=(("calc.py", "python"), ("tests/", "python"), ("native/", OTHER)))
    bare.write("native/one.oth", "x\n")
    chosen = checks.selected(settings)
    assert list(chosen) == [*checks.COMMON, *checks.PYTHON.checks(), OTHER_CHECK]
    assert set(checks.selected(settings, fast=True)) == {"ruff", "types", OTHER_CHECK}
    context = Context(bare.path, settings, (), False, frozenset(chosen))
    assert chosen[language_scope.NAME](context) == Result(language_scope.NAME, True, 3)
    assert chosen[OTHER_CHECK](context).ok is True
    assert checks.suffixes() == {"python": {".py", ".pyi"}, OTHER: {".oth"}}
    assert entry_hooks.has_fast_checks("native/One.OTH") and entry_hooks.has_fast_checks("a/b.py")
    assert not entry_hooks.has_fast_checks("a/b.cs")
    lines = cli.language_table(replace(settings, unchecked=("engines/",)))
    assert lines[0] == "python 場所: calc.py、tests/" and lines[10] == f"{OTHER} 場所: native/"
    assert lines[-1] == "検査の外に置いた場所: engines/" and len(lines) == 21


def test_a_language_without_fast_checks_does_not_trigger_the_checks_after_an_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(checks.KITS, OTHER, other(kit.has("types", OTHER_CHECK, passing)))
    assert not entry_hooks.has_fast_checks("native/one.oth") and checks.fast_suffixes() == {".py", ".pyi"}
    assert checks.fast_names() == {"ruff", "types"}


def test_the_table_marks_the_whole_repository_and_languages_not_in_use(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "KITS", {"python": checks.PYTHON, OTHER: COMPLETE})
    lines = cli.language_table(Config("python", ()))
    assert lines[0] == "python 場所: 全体" and lines[10] == f"{OTHER} 場所: 割り当てなし" and len(lines) == 20


def test_a_kit_that_breaks_the_promise_is_rejected_when_it_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    broken = replace(COMPLETE, slots=COMPLETE.slots[:-1])
    monkeypatch.setitem(checks.KITS, OTHER, broken)
    assert list(checks.selected(Config("python", ()))) == [*checks.COMMON, *checks.PYTHON.checks()]
    with pytest.raises(ConfigError) as caught:
        checks.selected(Config(None, (), languages=(("native/", OTHER),)))
    assert "この種類が書かれていない" in str(caught.value) and kit.HOW_TO_FILL in str(caught.value)


def test_kits_that_clash_are_rejected_when_both_are_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(checks.KITS, OTHER, other(kit.has("types", "types", passing)))
    with pytest.raises(ConfigError) as caught:
        checks.selected(Config(None, (), languages=(("core/", "python"), ("native/", OTHER))))
    assert "検査の名前 types が" in str(caught.value)


def test_the_languages_command_prints_the_table(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(bare.path)
    assert cli.main(["languages"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "python 場所: 全体" and printed[1:10] == list(kit.table(checks.PYTHON))
    assert printed[10] == "cpp 場所: 割り当てなし" and printed[11:20] == list(kit.table(checks.CPP))
    assert printed[20] == "csharp 場所: 割り当てなし" and printed[21:] == list(kit.table(checks.CSHARP))


def test_every_check_of_every_registered_language_has_a_scenario_it_must_stop() -> None:
    planned = (
        *manual.SCENARIOS,
        *population.SCENARIOS,
        *hooks.SCENARIOS,
        *stop.SCENARIOS,
        *ledger.SCENARIOS,
        *handoff.SCENARIOS,
        *lessons.SCENARIOS,
        *install.SCENARIOS,
        *mutation.SCENARIOS,
        *languages.SCENARIOS,
        *cpp.SCENARIOS,
        *csharp.SCENARIOS,
    )
    stopped = {name for scenario in planned for name in scenario.stoppers}
    missing = [name for found in checks.KITS.values() for name in found.checks() if name not in stopped]
    assert missing == [] and len(checks.KITS) >= 1


def test_the_registry_itself_keeps_the_promise() -> None:
    assert [problem for found in checks.KITS.values() for problem in kit.problems(found)] == []
    assert kit.clashes(checks.KITS, checks.COMMON) == ()
    assert Path(lab.TEMPLATE_ROOT / "src" / "mechanized_agent_dev" / "checks" / "__init__.py").is_file()
