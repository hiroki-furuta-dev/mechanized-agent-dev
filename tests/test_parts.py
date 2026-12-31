import json
import subprocess
from pathlib import Path

import pytest

from lab import mutation as spread
from lab import repo as lab
from lab import stop as scenarios
from mechanized_agent_dev import checks, config, parts, passed, tools
from mechanized_agent_dev.checks import python_mutation, python_test_parts, python_tests
from mechanized_agent_dev.model import Config, Context, Part, Result
from mechanized_agent_dev.parts import Record

MANY = (
    "import pytest\n\nfrom calc import add\n\n\n"
    '@pytest.mark.parametrize("value", [1, 2, 3, 4])\ndef test_値(value: int) -> None:\n    assert add(value, 1) == value + 1\n'
)


def committed(repo: lab.Repo) -> str:
    repo.write("tests/test_many.py", MANY)
    repo.must("git", "add", "-A")
    repo.must("git", "commit", "-q", "--no-verify", "-m", "tests")
    start = repo.head()
    scenarios.good(repo)
    repo.write("calc.py", spread.SPREAD_MODULE)
    repo.must("git", "add", "-A")
    repo.must("git", "commit", "-q", "--no-verify", "-m", "work")
    return start


def part(repo: lab.Repo, index: int, total: int = 3, joining: bool = False) -> Part:
    return Part(index, total, repo.path.parent / "share", joining)


def context(repo: lab.Repo, found: Part | None) -> Context:
    return Context(repo.path, Config("python", ()), (), False, frozenset(), "HEAD", "head", part=found)


def test_all_parts_together_run_every_test_once_and_the_second_stage_accepts_them(bare: lab.Repo) -> None:
    start = committed(bare)
    share = str(bare.path.parent / "share")
    shown = [bare.mad("check", "--base", start, "--part", f"{index}/3", "--share", share) for index in range(3)]
    assert [found.returncode for found in shown] == [0, 0, 0], [found.stdout for found in shown]
    assert "ok types" in shown[0].stdout and "ok test-first" in shown[0].stdout and "mutation" not in shown[0].stdout
    assert [found.stdout.splitlines()[0] for found in shown[1:]] == ["ok pytest 2件", "ok pytest 2件"]
    assert [len(found.stdout.splitlines()) for found in shown[1:]] == [2, 2]
    late = [bare.mad("check", "--base", start, "--part", f"{index}/3", "--join", share) for index in range(3)]
    assert [found.stdout.splitlines() for found in late] == [
        [
            "ok parts 6件",
            "ok mutation 1件",
            f"    変え方の候補は全体で 4 件。この分({index}/3)に割り当てた 1 件: 試した 1、試していない 0"
            "。同じ行のほかの変異 1 件は、どの分でも試していない",
            "合格",
        ]
        for index in range(3)
    ]
    assert passed.recorded(bare.path) == []
    (bare.path.parent / "share" / "part-1-of-3.json").unlink()
    broken = bare.mad("check", "--base", start, "--part", "0/3", "--join", share)
    assert broken.returncode == 1 and "NG parts" in broken.stdout and "3 個のうち 1 番" in broken.stdout


def test_the_options_must_be_used_together(bare: lab.Repo) -> None:
    for arguments in (
        ("--part", "0/3"),
        ("--share", "x"),
        ("--join", "x"),
        ("--part", "0/3", "--share", "x"),
        ("--base", "HEAD", "--part", "3/3", "--share", "x"),
        ("--base", "HEAD", "--part", "0/3"),
        ("--base", "HEAD", "--part", "0/3", "--share", "x", "--fast"),
    ):
        found = bare.mad("check", *arguments)
        assert found.returncode == 2 and "--part は --base と" in found.stderr and "直し方" in found.stderr


def test_a_part_is_read_only_in_its_shape(tmp_path: Path) -> None:
    assert parts.parse("0/3", tmp_path, False) == Part(0, 3, tmp_path)
    assert parts.parse("19/20", tmp_path, True) == Part(19, 20, tmp_path, True)
    for text in ("3/3", "0/21", "0/0", "1", "a/3", "0/3 ", "-1/3"):
        assert parts.parse(text, tmp_path, False) is None


def test_the_parts_divide_the_list_without_gaps(tmp_path: Path) -> None:
    names = tuple("abcdefg")
    divided = [parts.mine(names, Part(index, 3, tmp_path)) for index in range(3)]
    assert divided == [("a", "d", "g"), ("b", "e"), ("c", "f")]


def test_missing_repeated_and_unknown_tests_are_named() -> None:
    records = [Record(("a", "b"), 2, 1.0, {}), Record(("b", "x"), 2, 1.0, {})]
    assert parts.differences(("a", "b", "c"), records) == (
        "どの分でも流していないテスト 1 件: c",
        "2回以上流したテスト 1 件: b",
        "一覧に無いテスト 1 件: x",
    )
    assert parts.differences(("a", "b", "x"), [Record(("a",), 1, 1.0, {}), Record(("x", "b"), 2, 1.0, {})]) == ()
    assert parts.shown("多い", list("abcdefg")) == ("多い 7 件: a、b、c、d、e ほか 2 件",)


def test_the_second_stage_refuses_gaps_and_a_run_without_a_pass(bare: lab.Repo) -> None:
    names = parts.everything(bare.path) or ()
    assert names == ("tests/test_calc.py::test_add",)
    parts.save(part(bare, 0, 2), Record((), 0, 0.0, {}))
    parts.save(part(bare, 1, 2), Record(names, 0, 1.0, {}))
    nothing = python_test_parts.join(context(bare, part(bare, 0, 2, True)))
    assert not nothing.ok and "0件だった" in nothing.messages[0]
    parts.save(part(bare, 1, 2), Record((), 1, 1.0, {}))
    gap = python_test_parts.join(context(bare, part(bare, 0, 2, True)))
    assert (gap.ok, gap.count) == (False, 1) and "どの分でも流していないテスト 1 件" in gap.messages[0]
    assert gap.messages[-1] == parts.FIX and "直し方" in parts.FIX


def test_the_second_stage_hands_the_times_of_all_parts_to_the_next_check(bare: lab.Repo) -> None:
    names = parts.everything(bare.path) or ()
    parts.save(part(bare, 0, 2), Record(names, 1, 3.0, {"tests.test_calc": 2.0}))
    parts.save(part(bare, 1, 2), Record((), 0, 4.0, {"tests.test_calc": 0.5, "tests.test_b": 1.0}))
    python_tests.spent["tests.test_old"] = 9.0
    assert python_test_parts.join(context(bare, part(bare, 0, 2, True))) == Result(parts.NAME, True, 1)
    assert python_tests.seconds[-1] == 7.0
    assert python_tests.spent == {"tests.test_calc": 2.5, "tests.test_b": 1.0}
    assert python_test_parts.join(context(bare, None)) == Result(parts.NAME, True, 0)


def test_a_failing_test_and_a_file_that_does_not_load_fail_their_part_without_a_record(bare: lab.Repo) -> None:
    bare.write("tests/test_calc.py", lab.TEST.replace("== 5", "== 6"))
    failed = python_test_parts.run(context(bare, part(bare, 0)))
    assert not failed.ok and any("test_add" in line for line in failed.messages)
    empty = python_test_parts.run(context(bare, part(bare, 1)))
    assert (empty.ok, empty.count) == (True, 0)
    bare.write("tests/test_broken.py", "import no_such_module_here\n")
    for index in range(3):
        broken = python_test_parts.run(context(bare, part(bare, index)))
        assert not broken.ok and any("no_such_module_here" in line for line in broken.messages)
    assert sorted(path.name for path in part(bare, 0).share.iterdir()) == ["part-1-of-3.json"]


def test_a_part_that_runs_fewer_tests_than_it_was_given_fails(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(python_test_parts, "ran_count", no_tests_ran)
    found = python_test_parts.run(context(bare, part(bare, 0)))
    assert not found.ok and found.messages[0] == "割り当てたテスト 1 件のうち、流したのは 0 件だった"
    assert not part(bare, 0).share.exists()


def no_tests_ran(_report: Path) -> int:
    return 0


def test_a_list_that_does_not_match_its_own_count_is_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def says(code: int, text: str) -> None:
        def run(_root: Path, *_arguments: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], code, text, "")

        monkeypatch.setattr(tools, "pytest", run)

    says(0, "t.py::b\nt.py::a\n\n2 tests collected in 0.1s\n")
    assert parts.everything(tmp_path) == ("t.py::a", "t.py::b")
    says(0, "t.py::a\n\n2 tests collected in 0.1s\n")
    assert parts.everything(tmp_path) is None
    says(0, "t.py::a\nt.py::a\n\n2 tests collected in 0.1s\n")
    assert parts.everything(tmp_path) is None
    says(1, "t.py::a\n\n1 test collected in 0.1s\n")
    assert parts.everything(tmp_path) is None
    says(5, "no tests collected in 0.1s\n")
    assert parts.everything(tmp_path) == ()


def test_a_record_of_another_shape_is_not_read(tmp_path: Path) -> None:
    path = tmp_path / "x.json"
    good: dict[str, object] = {"tests": ["a"], "passed": 1, "seconds": 2, "spent": {"m": 1.5}}
    path.write_text(json.dumps(good), encoding="utf-8")
    assert parts.load(path) == Record(("a",), 1, 2.0, {"m": 1.5})
    others: tuple[dict[str, object], ...] = ({"tests": "a"}, {"passed": "1"}, {"seconds": None}, {"spent": 3})
    for other in others:
        path.write_text(json.dumps(good | other), encoding="utf-8")
        assert parts.load(path) is None
    path.write_text("{", encoding="utf-8")
    assert parts.load(path) is None and parts.load(tmp_path / "none.json") is None


def test_the_checks_are_divided_between_the_stages(bare: lab.Repo) -> None:
    chosen = checks.selected(config.load(bare.path), root=bare.path)
    first = [set(checks.parted(chosen, part(bare, index))) for index in range(3)]
    assert first == [set(chosen) - {python_mutation.NAME}, {python_tests.NAME}, {python_tests.NAME}]
    second = [list(checks.parted(chosen, part(bare, index, joining=True))) for index in range(3)]
    assert second == [[parts.NAME, python_mutation.NAME]] * 3
    others = {name: run for name, run in chosen.items() if name != python_tests.NAME}
    assert parts.NAME not in checks.parted(others, part(bare, 0, joining=True))
    both = chosen | {"cpp-mutation": chosen[python_mutation.NAME]}
    late = [set(checks.parted(both, part(bare, index, joining=True))) for index in range(2)]
    assert late == [{parts.NAME, python_mutation.NAME, "cpp-mutation"}, {parts.NAME, python_mutation.NAME}]
