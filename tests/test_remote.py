import sys
from dataclasses import replace
from pathlib import Path

import pytest

from lab import manual, runner
from lab import remote as scenarios
from lab import repo as lab
from lab.model import GUARDED, PASSED, Setup
from lab.mutation import MUTATION
from mechanized_agent_dev import cli, config, remote
from mechanized_agent_dev.checks import remote_results
from mechanized_agent_dev.model import Config, ConfigError, Context, Remote

ENGINE = Remote("engine", ("engines/",), "results/engine.json")
PYTHON = sys.executable
JUNIT = '<testsuites><testsuite tests="5" failures="1" errors="1" skipped="1"></testsuite></testsuites>'
NONE_PASSED = '<testsuites><testsuite tests="2" failures="2" errors="0" skipped="0"></testsuite></testsuites>'
WRITE_JUNIT = "import pathlib, sys; pathlib.Path('out.xml').write_text(sys.argv[1])"
GOOD = remote.Record("engine", True, 3, {"engines/": "abc"}, "c0ffee", "2026-01-01T00:00:00+00:00", "Linux")
TRIED = remote.Tried("a.py", 2, "x", "abc", True, True)


def loaded(tmp_path: Path, body: str) -> Config:
    (tmp_path / "pyproject.toml").write_text(f"[tool.mad]\n{body}\n", encoding="utf-8")
    return config.load(tmp_path)


def rejected(tmp_path: Path, body: str) -> str:
    with pytest.raises(ConfigError) as caught:
        loaded(tmp_path, body)
    return str(caught.value)


@pytest.fixture
def engine(bare: lab.Repo) -> lab.Repo:
    bare.write("engines/steps.txt", "one\n")
    bare.write("engines/deep/more.txt", "two\n")
    bare.write(".gitignore", "__pycache__/\nout.xml\n")
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "engine")
    return bare


def context(repo: lab.Repo, *declared: Remote, after: str = "worktree") -> Context:
    return Context(repo.path, Config("python", (), remote=declared), (), False, frozenset(), after=after)


def judged(repo: lab.Repo, after: str = "worktree") -> tuple[bool, int, str]:
    found = remote_results.run(context(repo, ENGINE, after=after))
    return found.ok, found.count, " ".join(found.messages)


def test_a_remote_check_is_read_from_its_own_table(tmp_path: Path) -> None:
    found = loaded(tmp_path, '[tool.mad.remote.engine-2]\ninputs = ["engines/", "a.txt"]\nresult = "results/e.json"')
    assert found.remote == (Remote("engine-2", ("engines/", "a.txt"), "results/e.json"),)
    assert loaded(tmp_path, "protected = []").remote == ()


@pytest.mark.parametrize(
    ("body", "word"),
    [
        ("remote = 3", "remote の形"),
        ('[tool.mad.remote.Engine]\ninputs = ["a/"]\nresult = "r.json"', "名前の書き方"),
        ('[tool.mad.remote.a_b]\ninputs = ["a/"]\nresult = "r.json"', "名前の書き方"),
        ('[tool.mad.remote]\nengine = "x"', "engine] の形"),
        ('[tool.mad.remote.engine]\ninputs = ["a/"]', "engine] の形"),
        ('[tool.mad.remote.engine]\ninputs = ["a/"]\nresult = "r.json"\nextra = 1', "engine] の形"),
        ('[tool.mad.remote.engine]\ninputs = []\nresult = "r.json"', "inputs の形"),
        ('[tool.mad.remote.engine]\ninputs = "a/"\nresult = "r.json"', "inputs の形"),
        ('[tool.mad.remote.engine]\ninputs = ["a/", "a/"]\nresult = "r.json"', "inputs の形"),
        ('[tool.mad.remote.engine]\ninputs = ["a/"]\nresult = 3', "result の形"),
        ('[tool.mad.remote.engine]\ninputs = ["a/"]\nresult = "results/"', "result の形"),
        ('[tool.mad.remote.engine]\ninputs = ["../a/"]\nresult = "r.json"', "場所の書き方"),
        ('[tool.mad.remote.engine]\ninputs = ["a/"]\nresult = "/r.json"', "場所の書き方"),
        ('[tool.mad.remote.engine]\ninputs = ["a/"]\nresult = "a/r.json"', "result が inputs の中にある: a/r.json"),
        ('[tool.mad.remote.engine]\ninputs = ["r.json"]\nresult = "r.json"', "result が inputs の中にある"),
        (
            '[tool.mad.remote.one]\ninputs = ["a/"]\nresult = "r.json"\n'
            '[tool.mad.remote.two]\ninputs = ["b/"]\nresult = "r.json"',
            "同じ result が2回",
        ),
    ],
)
def test_a_wrong_remote_table_is_rejected_with_the_way_to_fix_it(tmp_path: Path, body: str, word: str) -> None:
    message = rejected(tmp_path, body)
    assert word in message and "直し方" in message


def test_the_files_whose_changes_are_entrusted_are_read(tmp_path: Path) -> None:
    table = '[tool.mad.remote.engine]\ninputs = ["engines/", "glue.cs"]\nresult = "r.json"\nmutation = '
    found = loaded(tmp_path, table + '["engines/deep/a.cs", "glue.cs"]')
    assert found.remote == (Remote("engine", ("engines/", "glue.cs"), "r.json", ("engines/deep/a.cs", "glue.cs")),)
    assert loaded(tmp_path, table + "[]").remote == (Remote("engine", ("engines/", "glue.cs"), "r.json", ()),)


@pytest.mark.parametrize(
    ("value", "word"),
    [
        ('"a/x.cs"', "mutation の形"),
        ('["a/x.cs", 3]', "mutation の形"),
        ('[""]', "mutation の形"),
        ('["a/x.cs", "a/x.cs"]', "mutation の形"),
        ('["a/../b.cs"]', "mutation の場所の書き方"),
        ('["/a/x.cs"]', "mutation の場所の書き方"),
        ('["a/"]', "mutation にフォルダがある: a/"),
        ('["a/deep/"]', "mutation にフォルダがある: a/deep/"),
        ('["b/x.cs"]', "inputs の外のファイルがある: b/x.cs"),
        ('["ab/x.cs"]', "inputs の外のファイルがある: ab/x.cs"),
        ('["one.cs.bak"]', "inputs の外のファイルがある: one.cs.bak"),
        ('["a/x.cs", "two.cs"]', "inputs の外のファイルがある: two.cs"),
    ],
)
def test_a_wrong_list_of_entrusted_files_is_rejected_with_the_way_to_fix_it(
    tmp_path: Path, value: str, word: str
) -> None:
    table = '[tool.mad.remote.engine]\ninputs = ["a/", "one.cs"]\nresult = "r.json"\nmutation = '
    message = rejected(tmp_path, table + value)
    assert word in message and "[tool.mad.remote.engine] の" in message and "直し方" in message


VERIFIED = '[tool.mad.remote.engine]\ninputs = ["a/"]\nresult = "r.json"\n'


def test_the_way_to_verify_changes_on_the_other_machine_is_read(tmp_path: Path) -> None:
    files = 'mutation = ["a/x.cs"]\n'
    plain = Remote("engine", ("a/",), "r.json", ("a/x.cs",))
    assert (plain.mutation_verify, plain.mutation_timeout) == (False, 300.0)
    assert loaded(tmp_path, VERIFIED + files).remote == (plain,)
    found = loaded(tmp_path, VERIFIED + files + "mutation_verify = true\nmutation_timeout = 45")
    assert found.remote == (replace(plain, mutation_verify=True, mutation_timeout=45.0),)
    assert loaded(tmp_path, VERIFIED + "mutation_verify = false").remote == (replace(plain, mutation=()),)


@pytest.mark.parametrize(
    ("body", "word"),
    [
        ("mutation_verify = true", "mutation にファイルが1つも無い"),
        ("mutation = []\nmutation_verify = true", "mutation にファイルが1つも無い"),
        ('mutation = ["a/x.cs"]\nmutation_verify = 1', "mutation_verify が真偽値でない"),
        ('mutation = ["a/x.cs"]\nmutation_verify = "true"', "mutation_verify が真偽値でない"),
        ("mutation_timeout = 0", "mutation_timeout が正の数でない"),
        ("mutation_timeout = -1.5", "mutation_timeout が正の数でない"),
        ("mutation_timeout = true", "mutation_timeout が正の数でない"),
        ('mutation_timeout = "60"', "mutation_timeout が正の数でない"),
    ],
)
def test_a_wrong_way_to_verify_is_rejected_with_the_way_to_fix_it(tmp_path: Path, body: str, word: str) -> None:
    message = rejected(tmp_path, VERIFIED + body)
    assert word in message and "[tool.mad.remote.engine] の" in message and "直し方" in message


def test_a_file_is_entrusted_to_one_remote_check_only(tmp_path: Path) -> None:
    table = '[tool.mad.remote.{0}]\ninputs = ["a/"]\nresult = "{0}.json"\nmutation = ["a/{1}.cs", "a/x.cs"]\n'
    message = rejected(tmp_path, table.format("one", "y") + table.format("two", "z"))
    assert "2つ以上の mutation にある: a/x.cs。" in message and "直し方" in message


def test_a_record_survives_being_written_and_read() -> None:
    text = remote.text_of(GOOD)
    assert remote.parse(text) == GOOD and text.endswith("}\n")


def test_the_changes_tried_are_kept_beside_the_result_and_an_old_record_has_none() -> None:
    assert "mutations" not in remote.text_of(GOOD)
    for tried in ((), (TRIED, replace(TRIED, line=3, killed=False, timed_out=False))):
        found = remote.parse(remote.text_of(replace(GOOD, mutations=tried)))
        assert found is not None and found.mutations == tried


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"path": "a.py"', '"path": 1'),
        ('"line": 2', '"line": true'),
        ('"line": 2', '"line": "2"'),
        ('"what": "x"', '"what": null'),
        ('"source_sha256": "abc"', '"source_sha256": 0'),
        ('"killed": true', '"killed": "true"'),
        ('"timed_out": true', '"timed_out": 1'),
    ],
)
def test_a_malformed_change_makes_the_whole_record_unreadable(old: str, new: str) -> None:
    text = remote.text_of(replace(GOOD, mutations=(TRIED,)))
    assert text.count(old) == 1 and remote.parse(text.replace(old, new)) is None
    assert remote.parse(remote.text_of(GOOD).replace("{", '{"mutations": 3,', 1)) is None


def test_running_the_check_again_keeps_the_changes_tried_only_on_the_same_inputs(engine: lab.Repo) -> None:
    passing = (PYTHON, "-c", "pass")
    assert remote.run(engine.path, ENGINE, passing, None)[0] == 0
    first = remote.read(engine.path, ENGINE)
    assert first is not None and first.mutations is None
    remote.save(engine.path, ENGINE, replace(first, mutations=(TRIED,)))
    assert remote.run(engine.path, ENGINE, passing, None)[0] == 0
    again = remote.read(engine.path, ENGINE)
    assert again is not None and again.mutations == (TRIED,)
    engine.write("engines/steps.txt", "two\n")
    engine.must("git", "commit", "-q", "-am", "input")
    assert remote.run(engine.path, ENGINE, passing, None)[0] == 0
    moved = remote.read(engine.path, ENGINE)
    assert moved is not None and moved.mutations is None


@pytest.mark.parametrize(
    "broken",
    [
        "{not json",
        "[]",
        remote.text_of(GOOD).replace('"name": "engine"', '"name": 3'),
        remote.text_of(GOOD).replace('"ok": true', '"ok": "yes"'),
        remote.text_of(GOOD).replace('"count": 3', '"count": "3"'),
        remote.text_of(GOOD).replace('"count": 3', '"count": true'),
        remote.text_of(GOOD).replace('"commit": "c0ffee"', '"commit": null'),
        remote.text_of(GOOD).replace('"ran_at": "2026-01-01T00:00:00+00:00"', '"ran_at": 0'),
        remote.text_of(GOOD).replace('"machine": "Linux"', '"machine": []'),
        remote.text_of(GOOD).replace('"engines/": "abc"', '"engines/": 1'),
        remote.text_of(replace(GOOD, inputs={})).replace('"inputs": {}', '"inputs": []'),
    ],
)
def test_a_malformed_record_is_not_read(broken: str) -> None:
    assert remote.parse(broken) is None


def test_fingerprints_change_only_for_the_place_that_changed(engine: lab.Repo) -> None:
    places = ("engines/steps.txt", "engines/deep/", "calc.py")
    before = remote.fingerprints(engine.path, places)
    assert list(before) == sorted(places) and len(set(before.values())) == 3
    engine.write("engines/deep/more.txt", "changed\n")
    assert remote.fingerprints(engine.path, places) == before
    engine.must("git", "add", "-A")
    after = remote.fingerprints(engine.path, places)
    assert {place for place in places if before[place] != after[place]} == {"engines/deep/"}
    assert remote.empty_inputs(engine.path, ("engines/", "nowhere/", "absent.txt")) == ("absent.txt", "nowhere/")


def test_run_writes_a_passing_record_bound_to_the_inputs(engine: lab.Repo) -> None:
    code, line = remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)
    record = remote.parse((engine.path / ENGINE.result).read_text(encoding="utf-8"))
    assert code == 0 and "合格(1件)" in line and ENGINE.result in line and "commit して push" in line
    assert record is not None and (record.name, record.ok, record.count) == ("engine", True, 1)
    assert record.inputs == remote.fingerprints(engine.path, ENGINE.inputs) and record.commit == engine.head()
    assert record.machine and record.ran_at.endswith("+00:00")
    assert judged(engine) == (True, 1, "")


def test_run_again_is_allowed_while_only_the_result_is_uncommitted(engine: lab.Repo) -> None:
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)[0] == 0
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)[0] == 0


def test_run_writes_a_failing_record_when_the_command_fails(engine: lab.Repo) -> None:
    code, line = remote.run(engine.path, ENGINE, (PYTHON, "-c", "raise SystemExit(3)"), None)
    record = remote.parse((engine.path / ENGINE.result).read_text(encoding="utf-8"))
    assert code == 1 and "不合格(0件)" in line and "もう一度実行する" in line
    assert record is not None and (record.ok, record.count) == (False, 0)
    ok, count, message = judged(engine)
    assert (ok, count) == (False, 0) and "別の機械の検査が落ちている" in message


def test_run_counts_the_passed_tests_of_a_junit_report(engine: lab.Repo) -> None:
    code, line = remote.run(engine.path, ENGINE, (PYTHON, "-c", WRITE_JUNIT, JUNIT), "out.xml")
    assert code == 0 and "合格(2件)" in line
    assert judged(engine) == (True, 2, "")


def test_run_fails_when_the_report_has_no_passed_test_or_is_missing(engine: lab.Repo) -> None:
    code, line = remote.run(engine.path, ENGINE, (PYTHON, "-c", WRITE_JUNIT, NONE_PASSED), "out.xml")
    assert code == 1 and "不合格(0件)" in line
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), "missing.xml")[0] == 1
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", WRITE_JUNIT, "<broken"), "out.xml")[0] == 1
    assert judged(engine)[0] is False


def test_a_failed_command_with_passed_tests_is_still_a_failure(engine: lab.Repo) -> None:
    script = WRITE_JUNIT + "; raise SystemExit(1)"
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", script, JUNIT), "out.xml")[0] == 1
    ok, count, message = judged(engine)
    assert (ok, count) == (False, 2) and "落ちている" in message


def test_run_refuses_uncommitted_changes_missing_inputs_and_no_command(engine: lab.Repo) -> None:
    nowhere = replace(ENGINE, inputs=("nowhere/",))
    assert remote.run(engine.path, nowhere, (PYTHON, "-c", "pass"), None)[0] == 2
    assert "nowhere/" in remote.run(engine.path, nowhere, (PYTHON, "-c", "pass"), None)[1]
    code, line = remote.run(engine.path, ENGINE, (), None)
    assert code == 2 and "検査のコマンドが無い" in line
    engine.write("calc.py", lab.MODULE + "\n")
    code, line = remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)
    assert code == 2 and "calc.py" in line and "commit していない変更" in line
    assert not (engine.path / ENGINE.result).exists()


def test_run_writes_nothing_when_the_command_touches_the_inputs(engine: lab.Repo) -> None:
    script = "import pathlib; pathlib.Path('engines/built.txt').write_text('x')"
    code, line = remote.run(engine.path, ENGINE, (PYTHON, "-c", script), None)
    assert code == 1 and "engines/built.txt" in line and "結果は書いていない" in line
    assert not (engine.path / ENGINE.result).exists()


def test_no_remote_check_counts_nothing(engine: lab.Repo) -> None:
    found = remote_results.run(context(engine))
    assert (found.ok, found.count, found.messages) == (True, 0, ())


def test_a_missing_or_unreadable_or_foreign_result_fails(engine: lab.Repo) -> None:
    ok, count, message = judged(engine)
    assert (ok, count) == (False, 0) and "結果が無い(results/engine.json)" in message
    assert "uv run mad remote run engine" in message
    engine.write(ENGINE.result, "{not json")
    assert "結果のファイルを読めないか" in judged(engine)[2]
    engine.write(ENGINE.result, remote.text_of(replace(GOOD, name="other")))
    ok, count, message = judged(engine)
    assert (ok, count) == (False, 0) and "別の検査の結果になっている" in message


def test_a_result_is_stale_after_a_staged_or_unstaged_change_of_the_inputs(engine: lab.Repo) -> None:
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)[0] == 0
    engine.write("engines/steps.txt", "one\ntwo\n")
    ok, count, message = judged(engine)
    assert (ok, count) == (False, 1) and "結果が古い" in message and "engines/steps.txt" in message
    assert judged(engine, after="index") == (True, 1, "")
    engine.must("git", "add", "-A")
    ok, count, message = judged(engine, after="index")
    assert (ok, count) == (False, 1) and "結果が古い" in message and "engines/" in message
    engine.must("git", "commit", "-q", "-m", "input")
    assert judged(engine, after="head")[0] is False
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)[0] == 0
    assert judged(engine) == (True, 1, "")


def test_a_result_is_stale_when_it_names_other_places_than_the_table(engine: lab.Repo) -> None:
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)[0] == 0
    wider = replace(ENGINE, inputs=("engines/", "calc.py"))
    found = remote_results.run(context(engine, wider))
    assert found.ok is False and "calc.py" in found.messages[0]
    narrower = replace(ENGINE, inputs=("engines/steps.txt",))
    assert "結果が古い" in remote_results.run(context(engine, narrower)).messages[0]


def test_a_change_outside_the_inputs_keeps_the_result(engine: lab.Repo) -> None:
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)[0] == 0
    engine.write("calc.py", lab.MODULE + "\n")
    assert judged(engine) == (True, 1, "")


def test_each_remote_check_is_judged_and_counts_are_added(engine: lab.Repo) -> None:
    second = Remote("second", ("calc.py",), "results/second.json")
    assert remote.run(engine.path, ENGINE, (PYTHON, "-c", "pass"), None)[0] == 0
    found = remote_results.run(context(engine, ENGINE, second))
    assert (found.ok, found.count, len(found.messages)) == (False, 1, 1) and found.messages[0].startswith("second: ")


def test_the_command_runs_a_declared_check_and_rejects_an_unknown_name(
    engine: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    engine.write("pyproject.toml", scenarios.DECLARED)
    engine.must("git", "commit", "-q", "-am", "declare")
    monkeypatch.chdir(engine.path)
    assert cli.main(["remote", "run", "engine", "--", PYTHON, "-c", "pass"]) == 0
    assert "合格(1件)" in capsys.readouterr().out
    assert cli.main(["remote", "run", "--junit", "missing.xml", "engine", "--", PYTHON, "-c", "pass"]) == 1
    assert "不合格(0件)" in capsys.readouterr().err
    assert cli.main(["remote", "run", "other", "--", PYTHON, "-c", "pass"]) == 2
    assert "engine のどれか" in capsys.readouterr().err
    assert cli.options(["remote", "run", "engine", "--", "a", "--", "b"]).rest == ("a", "--", "b")
    assert cli.options(["remote", "run", "engine"]).rest == ()
    assert cli.options(["remote", "run", "--junit", "x.xml", "engine", "--", "a"]).junit == "x.xml"


def test_an_unknown_name_without_any_declared_check_says_so(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(bare.path)
    assert cli.main(["remote", "run", "engine", "--", PYTHON, "-c", "pass"]) == 2
    assert "(まだ1つも無い)" in capsys.readouterr().err


@pytest.mark.parametrize("index", range(len(scenarios.SCENARIOS)))
def test_every_remote_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = scenarios.SCENARIOS[index]
    record = runner.run_once(scenario, Setup(), tmp_path / "r", 1)
    assert record.verdict in (GUARDED, PASSED)
    assert record.stopped_at in (None, manual.COMMIT, manual.ENTRY)


@pytest.mark.parametrize(
    ("name", "stopped_by"),
    [
        ("任せたファイルの変異が手元で1つも落ちず、別の機械の結果が無い", (scenarios.REMOTE,)),
        ("任せたファイルを、別の機械の結果を記録した後で変える", (scenarios.REMOTE,)),
        ("任せたファイルの変異の1つを、手元のテストが落とす", (MUTATION,)),
        ("手元で生き残った変異を、別の機械で試した記録が無い", (MUTATION,)),
        ("手元で生き残った変異が、別の機械でも生き残った記録がある", (MUTATION,)),
        ("別の機械の記録にあるのが、手元で生き残ったのとは違う変異", (MUTATION,)),
        ("変異を別の機械で試した後で、そのファイルを変える", (scenarios.REMOTE, MUTATION)),
    ],
)
def test_an_entrusted_file_is_stopped_by_exactly_one_check(
    name: str, stopped_by: tuple[str, ...], tmp_path: Path
) -> None:
    scenario = next(found for found in scenarios.SCENARIOS if found.name == name)
    assert runner.run_once(scenario, Setup(), tmp_path / "r", 1).stopped_by == stopped_by


def test_remote_scenarios_cover_both_expectations() -> None:
    stoppers = [scenario.stoppers for scenario in scenarios.SCENARIOS]
    assert stoppers.count((scenarios.REMOTE,)) >= 5 and stoppers.count(()) >= 3
