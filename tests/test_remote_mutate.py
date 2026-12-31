import sys
from dataclasses import replace
from pathlib import Path

import pytest

from lab import repo as lab
from lab.remote import FAR_STRONG, FAR_WEAK, GLUE, GLUE_CALLED, GLUE_MODULE, GLUE_TRUTHY, VERIFYING
from mechanized_agent_dev import cli, remote, remote_mutate
from mechanized_agent_dev.checks import cpp_mutation, csharp_mutation, mutation_tally, python_mutation
from mechanized_agent_dev.checks.mutation_tally import Findings, Mutant, conclude, digest
from mechanized_agent_dev.model import Config, Context, Remote, Result

RESULT = "results/engine.json"
ENGINE = Remote("engine", (GLUE,), RESULT, (GLUE,), mutation_verify=True, mutation_timeout=60.0)
NOTE = "変え方の候補 3 件: 試した 2、試していない 1(同じ行のほかの変異 1)"
CPP = "native/glue.cpp"
SHARP = "core/Glue.cs"
SOURCES = {GLUE: GLUE_MODULE, CPP: "int f() { return 1 + 2; }\n", SHARP: "class A { bool F() => 1 > 2; }\n"}
EVERY = Remote("engine", ("native/", "core/", GLUE), RESULT, tuple(SOURCES), mutation_verify=True)


def program(text: str) -> tuple[str, ...]:
    return sys.executable, "-c", text


@pytest.fixture
def glued(bare: lab.Repo) -> lab.Repo:
    bare.write("pyproject.toml", VERIFYING)
    bare.must("git", "commit", "-q", "-am", "declare")
    bare.must("git", "switch", "-q", "-c", "work")
    for path, text in SOURCES.items():
        bare.write(path, text)
    bare.write("tests/test_glue.py", GLUE_CALLED)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "glue")
    return bare


def recorded(repo: lab.Repo, declared: Remote = ENGINE) -> remote.Record:
    found = remote.read(repo.path, declared)
    assert found is not None
    return found


def verdicts(repo: lab.Repo) -> list[tuple[int, str, bool, bool]]:
    return [(one.line, one.what, one.killed, one.timed_out) for one in recorded(repo).mutations or ()]


def test_every_change_the_command_catches_is_recorded_with_the_inputs(glued: lab.Repo) -> None:
    code, line = remote_mutate.run(glued.path, ENGINE, FAR_STRONG, "main")
    assert code == 0 and line.startswith(NOTE)
    assert "落ちた 2 件(時間切れ 0 件を含む)、生き残り 0 件" in line and "commit して push する" in line
    found = recorded(glued)
    assert (found.ok, found.count, found.commit) == (True, 1, glued.head())
    assert found.inputs == remote.fingerprints(glued.path, ENGINE.inputs)
    assert verdicts(glued) == [(2, "3 を 4 に変えた", True, False), (3, "戻り値を None に変えた", True, False)]
    made = {mutant.what: digest(mutant) for mutant in python_mutation.mutants(GLUE, GLUE_MODULE, None)}
    assert [one.source_sha256 for one in found.mutations or ()] == [
        made["3 を 4 に変えた"],
        made["戻り値を None に変えた"],
    ]
    assert (glued.path / GLUE).read_text(encoding="utf-8") == GLUE_MODULE
    assert remote_mutate.run(glued.path, ENGINE, FAR_STRONG, None)[0] == 0


def test_a_change_the_command_misses_is_named_and_recorded(glued: lab.Repo) -> None:
    code, line = remote_mutate.run(glued.path, ENGINE, FAR_WEAK, None)
    assert code == 1 and line.splitlines()[:2] == [f"変えても検査が落ちない: {GLUE}:2 3 を 4 に変えた", NOTE]
    assert "落ちた 1 件(時間切れ 0 件を含む)、生き残り 1 件" in line and "直し方" in line
    assert [killed for _line, _what, killed, _late in verdicts(glued)] == [False, True]


def test_a_change_that_never_ends_is_stopped_and_counts_as_caught(glued: lab.Repo) -> None:
    waits = program("import time\nfrom glue import scaled\ntime.sleep(0 if scaled(2) == 6 else 60)")
    code, line = remote_mutate.run(glued.path, replace(ENGINE, mutation_timeout=2.0), waits, None)
    assert code == 0 and "時間切れ 2 件を含む" in line
    assert [(killed, late) for _line, _what, killed, late in verdicts(glued)] == [(True, True)] * 2


def test_an_unchanged_copy_that_fails_before_or_after_the_changes_writes_nothing(glued: lab.Repo) -> None:
    code, line = remote_mutate.run(glued.path, ENGINE, program("print('broken here'); raise SystemExit(3)"), None)
    assert code == 1 and line.startswith("broken here\n変異を試す前に") and "直し方" in line
    leaves = program(
        "import pathlib\nfrom glue import scaled\nleft = pathlib.Path('left')\n"
        "if left.exists() or scaled(2) != 6:\n    left.touch()\n    raise SystemExit(1)"
    )
    code, line = remote_mutate.run(glued.path, ENGINE, leaves, None)
    assert code == 1 and "変異を試した後に" in line and "結果は書いていない" in line
    code, line = remote_mutate.run(glued.path, ENGINE, ("no-such-command-here",), None)
    assert code == 1 and "no-such-command-here" in line and "前の実行の残り" in line
    assert not (glued.path / RESULT).exists()


def test_a_time_limit_shorter_than_the_unchanged_command_is_refused(glued: lab.Repo) -> None:
    slow = program("import time; time.sleep(1.5)")
    code, line = remote_mutate.run(glued.path, replace(ENGINE, mutation_timeout=0.5), slow, None)
    assert code == 1 and "変異を試す前に" in line and "mutation_timeout(今は 0.5 秒)" in line
    assert line.startswith("0.5 秒で終わらなかった")
    warm = program(
        "import pathlib, time\nif not pathlib.Path('w').exists():\n    time.sleep(3)\npathlib.Path('w').touch()"
    )
    code, line = remote_mutate.run(glued.path, replace(ENGINE, mutation_timeout=2.5), warm, None)
    assert code == 1 and "生き残り 2 件" in line


def test_nothing_is_tried_without_files_a_command_a_clean_tree_or_a_change_to_make(glued: lab.Repo) -> None:
    code, line = remote_mutate.run(glued.path, replace(ENGINE, mutation=()), FAR_STRONG, None)
    assert code == 2 and "mutation が無いか" in line and "直し方" in line
    code, line = remote_mutate.run(glued.path, ENGINE, (), None)
    assert code == 2 and "検査のコマンドが無い" in line and "mad remote mutate" in line
    code, line = remote_mutate.run(glued.path, ENGINE, FAR_STRONG, "HEAD")
    assert code == 2 and "試す変異が1つも無い" in line and "--base を外して" in line
    glued.write("calc.py", lab.MODULE + "\n")
    code, line = remote_mutate.run(glued.path, ENGINE, FAR_STRONG, None)
    assert code == 2 and "commit していない変更がある: calc.py" in line
    assert not (glued.path / RESULT).exists()


def test_only_the_changed_lines_are_tried_from_the_base(glued: lab.Repo) -> None:
    before = glued.head()
    glued.write(GLUE, GLUE_MODULE.replace("value * 3", "value * 6 / 2"))
    glued.must("git", "commit", "-q", "-am", "next")
    code, _line = remote_mutate.run(glued.path, ENGINE, FAR_STRONG, before)
    assert code == 0 and [line for line, _what, _killed, _late in verdicts(glued)] == [2]


def test_a_result_of_the_whole_check_on_the_same_inputs_is_kept(glued: lab.Repo) -> None:
    assert remote.run(glued.path, ENGINE, program("raise SystemExit(1)"), None)[0] == 1
    first = recorded(glued)
    assert remote_mutate.run(glued.path, ENGINE, FAR_STRONG, None)[0] == 0
    found = recorded(glued)
    assert found == replace(first, mutations=found.mutations) and found.ok is False and len(verdicts(glued)) == 2
    remote.save(glued.path, ENGINE, replace(first, inputs={GLUE: "old"}))
    assert remote_mutate.run(glued.path, ENGINE, FAR_STRONG, None)[0] == 0 and recorded(glued).ok is True


def test_each_language_gets_its_own_changes(glued: lab.Repo) -> None:
    script = "import pathlib, sys; raise SystemExit(any(pathlib.Path(p).read_text() != t for p, t in {0!r}.items()))"
    code, _line = remote_mutate.run(glued.path, EVERY, program(script.format(SOURCES)), "main")
    tried = [(one.path, one.what, one.killed) for one in recorded(glued, EVERY).mutations or ()]
    assert code == 0 and tried == [
        (GLUE, "3 を 4 に変えた", True),
        (GLUE, "戻り値を None に変えた", True),
        (CPP, "2 を 3 に変えた", True),
        (SHARP, "2 を 3 に変えた", True),
    ]


def test_the_entry_takes_the_base_before_or_after_the_name(
    glued: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked = list[tuple[str, tuple[str, ...], str | None]]()

    def run(root: Path, declared: Remote, command: tuple[str, ...], base: str | None) -> tuple[int, str]:
        assert root == glued.path
        asked.append((declared.name, command, base))
        return len(asked) - 1, "試した"

    monkeypatch.chdir(glued.path)
    monkeypatch.setattr(remote_mutate, "run", run)
    codes = [
        cli.main(["remote", "mutate", *arguments])
        for arguments in (
            ("engine", "--base", "main", "--", "a", "--", "b"),
            ("engine", "--base=main", "--", "a"),
            ("--base", "main", "engine", "--", "a"),
            ("engine", "--", "a", "--base", "x"),
            ("engine", "--base", "main"),
        )
    ]
    assert codes == [0, 1, 2, 3, 4]
    assert asked == [
        ("engine", ("a", "--", "b"), "main"),
        ("engine", ("a",), "main"),
        ("engine", ("a",), "main"),
        ("engine", ("a", "--base", "x"), None),
        ("engine", (), "main"),
    ]
    shown = capsys.readouterr()
    assert (shown.out, shown.err) == ("試した\n", "試した\n" * 4)
    assert cli.main(["remote", "mutate", "other", "--", "a"]) == 2 and len(asked) == 5


def test_the_real_entry_records_the_changes(glued: lab.Repo) -> None:
    found = glued.mad("remote", "mutate", "engine", "--base", "main", "--", *FAR_STRONG)
    assert found.returncode == 0 and "生き残り 0 件" in found.stdout
    assert [killed for _line, _what, killed, _late in verdicts(glued)] == [True, True]
    assert glued.mad("remote", "mutate", "engine", "--base", "no-such-ref", "--", *FAR_STRONG).returncode == 2


def far_context(repo: lab.Repo, declared: Remote = ENGINE, after: str = "head") -> Context:
    settings = Config("python", (), remote=(declared,))
    return Context(repo.path, settings, (GLUE,), False, frozenset(), before_ref="main", after=after)


LANGUAGE_CASES = [
    (GLUE, python_mutation.mutants(GLUE, SOURCES[GLUE], None)),
    (CPP, cpp_mutation.mutants(CPP, SOURCES[CPP], None)),
    (SHARP, csharp_mutation.mutants(SHARP, SOURCES[SHARP], None)),
]


def judged(context: Context, alive: list[Mutant], killed: list[Mutant] | None = None) -> Result:
    found = [*alive, *(killed or [])]
    paths = list(dict.fromkeys(mutant.path for mutant in found))
    return conclude(context, "mutation", len(found), Findings(paths, found, killed or [], alive), (), "いつもの直し方")


def tried_all(repo: lab.Repo, mutants: list[Mutant]) -> remote.Record:
    listed = tuple(remote.Tried(one.path, one.line, one.what, digest(one), True) for one in mutants)
    inputs = remote.fingerprints(repo.path, EVERY.inputs)
    record = remote.recorded(repo.path, EVERY, True, 1, inputs, listed)
    remote.save(repo.path, EVERY, record)
    return record


@pytest.mark.parametrize(("path", "mutants"), LANGUAGE_CASES)
def test_survivors_pass_only_with_a_fresh_record_that_every_one_fell(
    path: str, mutants: list[Mutant], glued: lab.Repo
) -> None:
    context = far_context(glued, EVERY)
    places = "、".join(f"{one.path}:{one.line} {one.what}" for one in mutants)
    counts = f"別の機械(engine)で変異を確かめると宣言したファイル {path}: 変え方の候補 {len(mutants)} 件、試した "
    counts += f"{len(mutants)} 件、生き残り {len(mutants)} 件"
    missing = judged(context, mutants)
    assert missing.ok is False and missing.messages[0].endswith("(別の機械で変異を試した記録が無い)")
    assert f"このうち {len(mutants)} 件は、別の機械で落ちた記録が無い" in missing.messages[len(mutants)]
    record = tried_all(glued, mutants)
    assert judged(context, mutants) == Result(
        "mutation", True, len(mutants), (f"{counts}。別の機械で落ちた記録がある: {places}",)
    )
    listed = list(record.mutations or ())
    for changed, why in (
        (replace(listed[0], killed=False), "別の機械の試験でも落ちなかった"),
        (replace(listed[0], line=99), "この変異が記録に無い"),
        (replace(listed[0], path="other.py"), "この変異が記録に無い"),
        (replace(listed[0], what="別の変え方"), "この変異が記録に無い"),
        (replace(listed[0], source_sha256="0"), "この変異が記録に無い"),
    ):
        remote.save(glued.path, EVERY, replace(record, mutations=(changed, *listed[1:])))
        found = judged(context, mutants)
        place = f"{path}:{mutants[0].line} {mutants[0].what}"
        assert found.ok is False and found.messages[0] == f"コードを変えてもテストが落ちない: {place}({why})"
        assert len(found.messages) == 3 and "このうち 1 件は" in found.messages[1]
    remote.save(glued.path, EVERY, replace(record, name="other"))
    assert judged(context, mutants).ok is False


def test_a_record_of_other_inputs_does_not_prove_anything(glued: lab.Repo) -> None:
    mutants = LANGUAGE_CASES[0][1]
    record = tried_all(glued, mutants)
    remote.save(glued.path, EVERY, replace(record, inputs=record.inputs | {"core/": "old"}))
    found = judged(far_context(glued, EVERY), mutants)
    assert found.ok is False and "記録が古い。記録した後に入力が変わっている: core/" in found.messages[0]
    remote.save(glued.path, EVERY, record)
    glued.write("native/new.txt", "x\n")
    assert judged(far_context(glued, EVERY), mutants).ok is True
    unstaged = judged(far_context(glued, EVERY, after="worktree"), mutants)
    assert unstaged.ok is False and "native/new.txt" in unstaged.messages[0]


def test_the_way_to_fix_names_the_command_and_the_base(glued: lab.Repo) -> None:
    fix = judged(far_context(glued), LANGUAGE_CASES[0][1]).messages[-1]
    base = glued.must("git", "rev-parse", "main").stdout[:12]
    assert f"uv run mad remote mutate engine --base {base} -- <検査のコマンド>" in fix
    assert RESULT in fix and "commit する" in fix and "直し方" in fix


def test_a_survivor_is_judged_by_its_record_even_when_a_local_test_catches_another(glued: lab.Repo) -> None:
    mutants = LANGUAGE_CASES[0][1]
    tried_all(glued, mutants[1:])
    assert judged(far_context(glued, EVERY), mutants[1:], mutants[:1]).ok is True
    assert judged(far_context(glued, EVERY), mutants[:1], mutants[1:]).ok is False
    trusting = replace(EVERY, mutation_verify=False)
    assert judged(far_context(glued, trusting), mutants[1:], mutants[:1]).ok is False
    assert judged(far_context(glued, trusting), mutants).ok is True


def test_no_record_is_asked_for_while_nothing_survives(glued: lab.Repo) -> None:
    found = judged(far_context(glued, EVERY), [], LANGUAGE_CASES[0][1])
    assert found.ok is True and found.messages[0].endswith("生き残り 0 件")


@pytest.mark.parametrize("test", [GLUE_CALLED, GLUE_TRUTHY])
def test_the_real_check_accepts_what_the_real_command_recorded(test: str, glued: lab.Repo) -> None:
    glued.write("tests/test_glue.py", test)
    glued.must("git", "add", "-A")
    glued.must("git", "commit", "-q", "--allow-empty", "-m", "test")
    context = far_context(glued)
    assert python_mutation.run(context).ok is False
    assert remote_mutate.run(glued.path, ENGINE, FAR_WEAK, "main")[0] == 1
    assert "別の機械の試験でも落ちなかった" in python_mutation.run(context).messages[0]
    assert remote_mutate.run(glued.path, ENGINE, FAR_STRONG, "main")[0] == 0
    found = python_mutation.run(context)
    assert (found.ok, found.count) == (True, 2) and "別の機械で落ちた記録がある" in found.messages[0]


def numbered(path: str, count: int) -> list[Mutant]:
    return [Mutant(path, line, "x", f"{path}{line}") for line in range(count)]


def test_files_verified_elsewhere_are_picked_apart_so_other_changes_do_not_move_the_choice() -> None:
    glue, few, many = numbered(GLUE, 30), numbered("a.py", 2), numbered("a.py", 50)
    alone = python_mutation.selected(glue, (ENGINE,), 20)
    assert len(alone) == 20
    assert python_mutation.selected([*few, *glue], (ENGINE,), 20) == [*few, *alone]
    crowded = python_mutation.selected([*many, *glue], (ENGINE,), 20)
    assert len(crowded) == 40 and crowded[20:] == alone
    trusting = replace(ENGINE, mutation_verify=False)
    assert python_mutation.selected([*many, *glue], (trusting,), 20) == python_mutation.chosen([*many, *glue], 20)
    assert mutation_tally.tally([*many, *glue], len(crowded), 40, (), None) == (
        "変え方の候補 80 件: 試した 40、試していない 40(1回に試す数の上限を超えた 40)",
    )
