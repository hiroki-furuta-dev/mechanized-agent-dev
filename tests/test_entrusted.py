from dataclasses import replace
from pathlib import Path

import pytest

from lab import repo as lab
from lab.remote import GLUE, GLUE_CALLED, GLUE_MODULE, GLUE_TRUTHY
from mechanized_agent_dev.checks import python_mutation
from mechanized_agent_dev.checks.mutation_tally import ENTRUSTED_FIX, Findings, Mutant, conclude, entrusted, share
from mechanized_agent_dev.model import Config, Context, Part, Remote, Result

ENGINE = Remote("engine", ("a.py", "b.py"), "engine.json", ("a.py", "b.py"))
DEVICE = Remote("device", ("c.py",), "device.json", ("c.py",))
PLAIN = Remote("plain", ("d.py",), "plain.json")
GLUED = Remote("engine", (GLUE,), "engine.json", (GLUE,))
FIX = "いつもの直し方"
NOTE = "件数の内訳"
GLUE_PLACES = f"{GLUE}:2 戻り値を None に変えた、{GLUE}:2 * を + に変えた、{GLUE}:2 3 を 4 に変えた"
UNCHECKED = "(値を変えると気づくかは確かめていない)"


def at(path: str, line: int) -> Mutant:
    return Mutant(path, line, "x", f"{path}{line}")


def context(root: Path, *remotes: Remote, changed: tuple[str, ...] = (), part: Part | None = None) -> Context:
    return Context(root, Config("python", (), remote=remotes), changed, False, frozenset(), part=part)


def concluded(killed: list[Mutant], alive: list[Mutant], *untried: Mutant) -> Result:
    found = [*killed, *alive, *untried]
    findings = Findings(sorted({mutant.path for mutant in found}), found, killed, alive)
    given = context(Path(), ENGINE, DEVICE, PLAIN)
    return conclude(given, "mutation", len(killed) + len(alive), findings, (NOTE,), FIX)


def said(path: str, remote: str, counts: str) -> str:
    return f"別の機械({remote})に任せると宣言したファイル {path}: {counts}"


def test_only_the_files_named_for_mutation_are_entrusted() -> None:
    assert entrusted((ENGINE, DEVICE, PLAIN)) == {"a.py": "engine", "b.py": "engine", "c.py": "device"}
    assert entrusted(()) == {}


def test_places_no_local_test_catches_are_left_to_the_named_machine_and_listed() -> None:
    assert concluded([at("d.py", 9)], [at("a.py", 1), at("a.py", 2), at("c.py", 3)], at("a.py", 4)) == Result(
        "mutation",
        True,
        4,
        (
            said("a.py", "engine", "変え方の候補 3 件、試した 2 件、生き残り 2 件")
            + f"。別の機械(engine)に任せた: a.py:1 x、a.py:2 x{UNCHECKED}",
            said("c.py", "device", "変え方の候補 1 件、試した 1 件、生き残り 1 件")
            + f"。別の機械(device)に任せた: c.py:3 x{UNCHECKED}",
            NOTE,
        ),
    )


def test_one_caught_change_in_the_same_file_keeps_its_survivors_failing() -> None:
    assert concluded([at("a.py", 1)], [at("a.py", 2), at("b.py", 3)]) == Result(
        "mutation",
        False,
        3,
        (
            "コードを変えてもテストが落ちない: a.py:2 x",
            said("a.py", "engine", "変え方の候補 2 件、試した 2 件、生き残り 1 件")
            + "。手元のテストが 1 件を落とした(手元で確かめられる)ので、任せずに不合格にする",
            said("b.py", "engine", "変え方の候補 1 件、試した 1 件、生き残り 1 件")
            + f"。別の機械(engine)に任せた: b.py:3 x{UNCHECKED}",
            NOTE,
            ENTRUSTED_FIX,
        ),
    )


def test_an_entrusted_file_is_named_even_when_nothing_survived_or_was_tried() -> None:
    assert concluded([at("a.py", 1)], [], at("b.py", 2)).messages == (
        said("a.py", "engine", "変え方の候補 1 件、試した 1 件、生き残り 0 件"),
        said("b.py", "engine", "変え方の候補 1 件、試した 0 件、生き残り 0 件"),
        NOTE,
    )
    assert concluded([at("d.py", 1)], []).messages == (NOTE,)


def test_the_way_to_fix_depends_on_the_file_that_failed() -> None:
    plain = concluded([], [at("d.py", 1), at("d.py", 2), at("a.py", 3)])
    assert plain.ok is False and [line for line in plain.messages if line in (FIX, ENTRUSTED_FIX)] == [FIX]
    assert sum("コードを変えても" in line for line in plain.messages) == 2
    both = concluded([at("a.py", 1)], [at("d.py", 1), at("a.py", 3)])
    assert both.messages[-2:] == (FIX, ENTRUSTED_FIX)
    assert "別の機械の試験で、この値を変えると結果が変わる形にする" in ENTRUSTED_FIX
    assert "スタブ" in ENTRUSTED_FIX and "足さない" in ENTRUSTED_FIX


def test_changes_of_one_entrusted_file_stay_in_one_part_and_nothing_is_lost() -> None:
    picked = [at(path, line) for line in range(3) for path in ("a.py", "d.py", "c.py", "e.py")]
    for total in range(1, 6):
        parts = [share(picked, (ENGINE, DEVICE, PLAIN), Part(index, total, Path())) for index in range(total)]
        assert sorted(str(mutant) for part in parts for mutant in part) == sorted(str(mutant) for mutant in picked)
        for path in ("a.py", "c.py"):
            assert sum(any(mutant.path == path for mutant in part) for part in parts) == 1
    assert share(picked, (ENGINE,), None) == picked
    assert [share(picked, (PLAIN,), Part(index, 3, Path())) for index in range(3)] == [
        picked[index::3] for index in range(3)
    ]


def glued(repo: lab.Repo, test: str, module: str = GLUE_MODULE) -> Context:
    repo.write(GLUE, module)
    repo.write("tests/test_glue.py", test)
    return context(repo.path, GLUED, changed=(GLUE, "tests/test_glue.py"))


def test_python_leaves_an_entrusted_file_that_no_test_catches(bare: lab.Repo) -> None:
    given = glued(bare, GLUE_CALLED)
    counts = said(GLUE, "engine", "変え方の候補 3 件、試した 3 件、生き残り 3 件")
    assert python_mutation.run(given) == Result(
        "mutation", True, 3, (f"{counts}。別の機械(engine)に任せた: {GLUE_PLACES}{UNCHECKED}",)
    )
    plain = python_mutation.run(replace(given, config=Config("python", ())))
    assert plain.ok is False and len(plain.messages) == 4 and plain.messages[-1] == python_mutation.FIX


def test_python_fails_an_entrusted_file_when_one_change_is_caught(bare: lab.Repo) -> None:
    found = python_mutation.run(glued(bare, GLUE_TRUTHY))
    assert (found.ok, found.count) == (False, 3)
    assert found.messages[:2] == (
        f"コードを変えてもテストが落ちない: {GLUE}:2 * を + に変えた",
        f"コードを変えてもテストが落ちない: {GLUE}:2 3 を 4 に変えた",
    )
    assert "手元のテストが 1 件を落とした" in found.messages[2] and found.messages[3:] == (ENTRUSTED_FIX,)


@pytest.mark.parametrize(("test", "verdicts"), [(GLUE_CALLED, [True, True]), (GLUE_TRUTHY, [False, True])])
def test_python_judges_an_entrusted_file_in_the_same_way_when_divided(
    test: str, verdicts: list[bool], bare: lab.Repo
) -> None:
    whole = glued(bare, test)
    parts = [python_mutation.run(replace(whole, part=Part(index, 2, Path(), joining=True))) for index in range(2)]
    assert [found.ok for found in parts] == verdicts and [found.count for found in parts] == [3, 0]
    assert [sum(GLUE in line and "宣言した" in line for line in found.messages) for found in parts] == [1, 0]


def test_an_entrusted_file_without_a_change_to_make_is_named_in_every_part(bare: lab.Repo) -> None:
    whole = glued(bare, GLUE_CALLED, "SCALE = 3\n")
    line = said(GLUE, "engine", "変え方の候補 0 件、試した 0 件、生き残り 0 件")
    for part in (None, Part(0, 2, Path(), joining=True), Part(1, 2, Path(), joining=True)):
        assert python_mutation.run(replace(whole, part=part)) == Result("mutation", True, 0, (line,))
