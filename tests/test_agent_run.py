import json
import os
import shlex
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from lab import repo as lab
from lab import unattended
from mechanized_agent_dev import agent_run, boundary, cli, config, gitio, run_report, stop
from mechanized_agent_dev.agent_run import Ended, Stream
from mechanized_agent_dev.model import ConfigError, RunSettings

CHECKER = [sys.executable, "-P", "-c", cli.ENTRY]
PASSING = [sys.executable, "-c", """print('{"ok": true, "checks": [{"name": "x", "ok": true}]}')"""]
ROW = {"inputTokens": 1, "cacheCreationInputTokens": 20, "cacheReadInputTokens": 300, "outputTokens": 4000}
OLD_ROW = {"input_tokens": 5, "cache_creation_input_tokens": 60, "cache_read_input_tokens": 700, "output_tokens": 8000}
SPAWNING = """\
import subprocess, sys, time
code = "import pathlib, time; time.sleep(6); pathlib.Path('survived').write_text('x')"
subprocess.Popen([sys.executable, "-c", code])
print("before the end", flush=True)
time.sleep(float(sys.argv[1]))
"""


def stream(*events: Mapping[str, object]) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


def loaded(tmp_path: Path, body: str) -> RunSettings:
    (tmp_path / "pyproject.toml").write_text(f"[tool.mad]\n{body}\n", encoding="utf-8")
    return config.load(tmp_path).run


def driven(
    monkeypatch: pytest.MonkeyPatch,
    repo: lab.Repo,
    env: dict[str, str],
    checker: list[str] | None = None,
    settings: RunSettings | None = None,
) -> run_report.Record:
    for key, value in {**{key: repo.env[key] for key in repo.env if key.startswith("GIT_")}, **env}.items():
        monkeypatch.setenv(key, value)
    asked = agent_run.job("指示", "題材")
    return agent_run.run(repo.path, asked, settings or RunSettings(), PASSING if checker is None else checker)


def test_the_run_settings_are_read_from_their_own_table(tmp_path: Path) -> None:
    assert loaded(tmp_path, "") == RunSettings(40, 2.0, 900.0, 3600.0, (), (), False)
    body = (
        "[tool.mad.run]\nmax_turns = 5\nmax_budget_usd = 1\ntimeout = 2.5\ncheck_timeout = 60\n"
        'command = ["agent", "a b"]\nnotify = "send \'to me\'"\nnotify_always = true'
    )
    assert loaded(tmp_path, body) == RunSettings(5, 1.0, 2.5, 60.0, ("agent", "a b"), ("send", "to me"), True)
    apart = loaded(tmp_path, '[tool.mad.run]\nworktree = true\nisolate = "systemd"')
    assert apart == RunSettings(worktree=True, isolate="systemd")
    assert (RunSettings().worktree, RunSettings().isolate) == (False, "none")


@pytest.mark.parametrize(
    ("line", "word"),
    [
        ("turns = 3", "使えるキー"),
        ("max_turns = 0", "max_turns が正の数でない"),
        ("max_turns = 1.5", "max_turns が整数でない"),
        ("max_turns = true", "max_turns が正の数でない"),
        ("max_budget_usd = -1", "max_budget_usd が正の数でない"),
        ("max_budget_usd = inf", "max_budget_usd が正の数でない"),
        ('timeout = "900"', "timeout が正の数でない"),
        ("check_timeout = 0", "check_timeout が正の数でない"),
        ("command = []", "command の形"),
        ('command = ""', "command の形"),
        ('notify = "send \'x"', "notify の形"),
        ("notify = 3", "notify の形"),
        ("notify_always = 1", "notify_always が真偽値でない"),
        ('worktree = "yes"', "worktree が真偽値でない"),
        ('isolate = "docker"', "isolate が、使える値でない: docker"),
        ("isolate = true", "isolate が、使える値でない: True"),
    ],
)
def test_a_wrong_run_table_is_rejected_with_the_way_to_fix_it(tmp_path: Path, line: str, word: str) -> None:
    with pytest.raises(ConfigError) as caught:
        loaded(tmp_path, f"[tool.mad.run]\n{line}")
    assert word in str(caught.value) and "直し方" in str(caught.value)
    with pytest.raises(ConfigError, match="使えるキー"):
        loaded(tmp_path, "run = 3")


def test_the_session_and_the_waivers_do_not_reach_the_agent() -> None:
    kept = {"PATH": "p", "CLAUDE_CODE_OAUTH_TOKEN": "t", "CLAUDE_CONFIG_DIR": "d", "ANTHROPIC_API_KEY": "k"}
    dropped = {
        "CLAUDECODE": "1",
        "CLAUDE_CODE_SESSION_ID": "s",
        "MAD_ALLOW_PROTECTED": "1",
        "MAD_ALLOW_WEAKENING": "1",
        "MAD_REVIEWER": "1",
        "GIT_DIR": "g",
    }
    assert agent_run.environment({**kept, **dropped}) == {**kept, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


def test_the_command_carries_the_limits_and_can_be_replaced() -> None:
    settings = RunSettings(max_turns=7, max_budget_usd=0.5)
    words = agent_run.command(settings, "")
    assert words[:2] == ["claude", "-p"] and "--no-session-persistence" in words and "stream-json" in words
    assert words[-4:] == ["--max-turns", "7", "--max-budget-usd", "0.5"]
    declared = RunSettings(max_turns=7, command=("other", "--limit={max_turns}"))
    assert agent_run.command(declared, "") == ["other", "--limit=7"]
    assert agent_run.command(declared, "third 'a b'") == ["third", "a b"]
    with pytest.raises(ConfigError, match="MAD_RUN_COMMAND"):
        agent_run.command(settings, "'open")


def test_the_job_is_named_after_its_first_line() -> None:
    assert agent_run.job("\n  足す  関数を\n二行目", None).name == "足す 関数を"
    assert agent_run.job("x" * 50, None).name == "x" * 40 + "…"
    assert agent_run.job("x", " 名前\n2 ") == agent_run.Job("x", "名前 2")
    with pytest.raises(ConfigError, match="指示が空"):
        agent_run.job(" \n", "名前")


def test_the_stream_gives_the_usage_of_every_model_in_the_last_result() -> None:
    first = {"type": "result", "is_error": False, "num_turns": 1, "total_cost_usd": 0.1, "result": "途中"}
    last = {**first, "subtype": "success", "num_turns": 6, "total_cost_usd": 0.75, "result": "終わり"}
    models = {"usage": {"input_tokens": 0, "output_tokens": 0}, "modelUsage": {"a": ROW, "b": ROW}}
    hook = {"type": "system", "subtype": "hook_response", "hook_name": "Stop", "outcome": "success"}
    other = {**hook, "hook_name": "PreToolUse:Bash"}
    text = stream(hook, other, first, {**last, **models}) + "not json\n[]\n"
    assert agent_run.read(text) == Stream(True, False, "success", "終わり", "", 6, 8642, 0.75, 1)
    assert agent_run.read(stream({**last, "usage": OLD_ROW})).tokens == 8765
    assert agent_run.read(stream(last)).tokens is None
    assert agent_run.read(stream(hook)) == Stream(stop_hooks=1)
    broken = agent_run.read(stream({"type": "result", "is_error": True, "errors": ["a", "b"]}))
    assert broken.failed and broken.errors == "a / b" and broken.cost_usd is None and broken.turns is None


def test_each_way_a_run_ends_early_has_its_own_reason() -> None:
    settings = RunSettings(max_turns=4, max_budget_usd=0.5, timeout=30)
    done = Stream(finished=True, kind="success", cost_usd=0.5)

    def reason(ended: Ended, read: Stream, standard: bool = True) -> str:
        return agent_run.trouble(ended, read, settings, standard) or ""

    fine = Ended(0, "", "")
    assert reason(fine, done) == ""
    assert reason(Ended(None, "", ""), done) == "時間の上限(30 秒)までに終わらなかったので、止めた"
    assert reason(Ended(1, "", ""), Stream(True, True, "error_max_turns")) == "ターン数の上限(4)に達した"
    over = Stream(True, True, "error_max_budget_usd", cost_usd=0.6)
    assert reason(Ended(1, "", ""), over) == "費用の上限(0.5 USD)を超えた(使った費用 0.6000 USD)"
    assert "費用の上限" in reason(fine, Stream(True, kind="success", cost_usd=0.51))
    assert reason(Ended(1, "", "a\nlast\n"), Stream()) == "エージェントが異常終了した(終了コード 1): last"
    assert reason(Ended(-9, "", ""), Stream()).endswith("(終了コード -9): 出力に理由が無い")
    assert reason(fine, Stream(True, True, said="断った")).endswith("(終了コード 0): 断った")
    assert reason(fine, Stream(True, True, said="断った", errors="理由")).endswith(": 理由")
    assert "終わりの結果の行が無い" in reason(fine, Stream())
    assert reason(fine, Stream(), standard=False) == ""


@pytest.mark.parametrize(("seconds", "limit", "code"), [("60", 3.0, None), ("0", 60.0, 0)])
def test_the_children_of_the_agent_are_stopped_with_its_session(
    tmp_path: Path, seconds: str, limit: float, code: int | None
) -> None:
    started = time.monotonic()
    ended = agent_run.execute([sys.executable, "-c", SPAWNING, seconds], tmp_path, dict(os.environ), "", limit)
    spent = time.monotonic() - started
    assert (ended.code, ended.out) == (code, "before the end\n") and spent < 30
    time.sleep(8)
    assert not (tmp_path / "survived").exists()


def test_the_instruction_is_given_on_the_standard_input(tmp_path: Path) -> None:
    script = "import sys; print(sys.stdin.read().upper()); print('e', file=sys.stderr); sys.exit(4)"
    ended = agent_run.execute([sys.executable, "-c", script], tmp_path, dict(os.environ), "--do it", 30)
    assert ended == Ended(4, "--DO IT\n", "e\n")
    absent = agent_run.execute(["no-such-agent"], tmp_path, dict(os.environ), "", 30)
    assert absent.code == 127 and "起動できなかった" in absent.err and "no-such-agent" in absent.err


def printing(text: str, code: int = 0) -> list[str]:
    return [sys.executable, "-c", "import sys; print(sys.argv[1]); sys.exit(int(sys.argv[2]))", text, str(code)]


def test_the_outer_check_names_what_failed_and_never_passes_on_a_doubt(tmp_path: Path) -> None:
    env = dict(os.environ)

    def seen(text: str, code: int = 0) -> agent_run.Checked:
        return agent_run.examine(printing(text, code), tmp_path, "HEAD", env, 30)

    good = '{"ok": true, "checks": [{"name": "a", "ok": true}]}'
    assert seen(good) == agent_run.Checked(True)
    assert not seen(good, 1).ok and not seen('{"ok": false, "checks": []}').ok
    assert "0件だった" in seen('{"ok": false, "checks": [], "notes": ["0件だった"]}', 1).trouble
    assert "結果を出せなかった" in seen("壊れた", 2).trouble
    many = {"name": "b", "ok": False, "messages": [f"m{number}" for number in range(7)]}
    row = {"name": "c", "ok": False, "messages": ["一\n二"]}
    failed = seen(json.dumps({"ok": False, "checks": [{"name": "a", "ok": True}, many, row]}), 1)
    assert failed.failed == ("b", "c") and failed.trouble == "" and not failed.ok
    assert failed.details == (*(f"b: m{number}" for number in range(5)), "b: (残りの 2 行を省いた)", "c: 一 二")
    waiting = [sys.executable, "-c", "import time; time.sleep(60)"]
    late = agent_run.examine(waiting, tmp_path, "HEAD", env, 1)
    assert (late.ok, late.trouble) == (False, "検査が 1 秒で終わらなかった")
    assert agent_run.check_details("d", list("abcdef"))[-1] == "d: (残りの 1 行を省いた)"
    assert agent_run.check_details("d", list("abcde"))[-1] == "d: e"


def test_only_the_unresolved_lines_added_by_the_run_are_read() -> None:
    old = '{"key": "old", "reason": "前"}\n'
    new = json.dumps({"key": "reviewer", "reason": "名前が\n違う", "report": "正しい"}) + "\n"
    assert agent_run.newly_unresolved(old, old) == ()
    found = agent_run.newly_unresolved(old, old + new + "\nちぎれた\n")
    assert found == ("reviewer: 名前が 違う / エージェントの報告: 正しい", "ちぎれた")
    assert agent_run.newly_unresolved(old, "") == (agent_run.REWRITTEN,)
    assert agent_run.newly_unresolved("", old) == ("old: 前",)


def test_a_good_run_is_recorded_with_its_change_and_cost(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    start = bare.head()
    record = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD), CHECKER)
    assert (record.ok, record.stopped_at, record.reason, record.failed_checks) == (True, None, "", ())
    assert (record.start_commit, record.end_commit) == (start, bare.head()) and start != bare.head()
    assert record.changed == ("calc.py", "tests/test_calc.py") and record.unresolved == record.warnings == ()
    assert (record.turns, record.tokens, record.cost_usd, record.said) == (3, 1000, 0.25, "終わった")
    assert record.name == "題材" and record.seconds > 0 and run_report.moment(record.at) is not None


def test_a_run_that_did_not_end_well_is_not_checked(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    never = [sys.executable, "-c", "open('checked', 'w')"]
    env = unattended.agent(bare, unattended.GOOD, code=3, unresolved=unattended.LEFT, ended={})
    record = driven(monkeypatch, bare, env, never)
    assert (record.ok, record.stopped_at) == (False, agent_run.RUNNING) and "終了コード 3" in record.reason
    assert record.changed == ("calc.py", "tests/test_calc.py") and len(record.unresolved) == 1
    assert record.warnings == (agent_run.NO_USAGE,) and not (bare.path / "checked").exists()


def test_a_start_that_is_not_clean_runs_nothing(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(7):
        bare.write(f"left{number}.txt", "x")
    record = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD))
    assert (record.ok, record.stopped_at) == (False, agent_run.BEFORE) and record.start_commit == bare.head()
    assert "left0.txt, left1.txt, left2.txt, left3.txt, left4.txt ほか 2件" in record.reason
    assert (record.turns, record.tokens, record.cost_usd) == (0, 0, 0.0)
    assert "triple" not in (bare.path / "calc.py").read_text(encoding="utf-8")


def test_a_repository_without_a_commit_is_not_started(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert "commit が1つも無い" in (agent_run.start_problem(tmp_path) or "")


def test_work_left_out_of_the_commit_or_unresolved_is_not_a_pass(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD, commit=False))
    assert (left.ok, left.stopped_at) == (False, agent_run.RESULT)
    assert left.reason == "commit していない変更が残った: calc.py, tests/test_calc.py"
    bare.must("git", "checkout", "-q", ".")
    found = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD, unresolved=unattended.LEFT))
    assert (found.ok, found.stopped_at) == (False, agent_run.UNRESOLVED) and "1件、未解決" in found.reason
    assert found.unresolved == ("reviewer: triple の名前が違う",)


def test_a_check_that_gives_no_result_is_not_a_pass(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    silent = [sys.executable, "-c", "import sys; sys.exit('設定を読めない')"]
    found = driven(monkeypatch, bare, unattended.agent(bare, unattended.GOOD), silent)
    assert (found.stopped_at, found.failed_checks) == (agent_run.CHECKING, ())
    assert found.reason == "検査が結果を出せなかった: 設定を読めない"
    assert agent_run.spent(1.0, 3.128) == 2.13


def test_a_commit_that_drops_the_start_is_not_a_pass(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    env = unattended.agent(bare, unattended.GOOD)
    script = bare.path.parent / "rewrite.sh"
    bare.write("more.txt", "x")
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "--no-verify", "-m", "second")
    script.write_text(f"git reset -q --hard HEAD^\n{env[agent_run.COMMAND_VARIABLE]}\n", encoding="utf-8")
    record = driven(monkeypatch, bare, {agent_run.COMMAND_VARIABLE: f"sh {script}"})
    assert (record.stopped_at, record.reason) == (
        agent_run.RESULT,
        "開始の commit が、今のブランチの履歴から無くなった",
    )


def test_a_repository_the_agent_broke_is_still_reported(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    record = driven(monkeypatch, bare, {agent_run.COMMAND_VARIABLE: "rm -r .git/objects"})
    assert (record.ok, record.stopped_at) == (False, agent_run.RUNNING) and "リポジトリを読めない" in record.reason


def test_the_standard_command_warns_when_the_stop_hook_never_ran() -> None:
    done = Stream(finished=True, cost_usd=1.0)
    assert agent_run.notes(done, True) == (agent_run.NO_STOP_HOOK,) and agent_run.notes(done, False) == ()
    assert agent_run.notes(Stream(finished=True, cost_usd=1.0, stop_hooks=1), True) == ()
    assert agent_run.notes(Stream(finished=True, failed=True, cost_usd=1.0), True) == ()
    assert agent_run.notes(Stream(), True) == (agent_run.NO_USAGE,)


def record(ok: bool) -> run_report.Record:
    return run_report.Record("2026-01-01T00:00:00+00:00", "題材", ok, None if ok else "検査", "", "a", "b", 1.0)


def test_a_notice_is_sent_for_failures_and_for_passes_only_when_asked(tmp_path: Path) -> None:
    target = tmp_path / "notice.json"
    settings = RunSettings(notify=("tee", str(target)))
    assert agent_run.notify(tmp_path, record(True), settings) is None and not target.exists()
    assert agent_run.notify(tmp_path, record(False), RunSettings()) is None
    assert agent_run.notify(tmp_path, record(False), settings) == (True, "送った")
    sent = boundary.table(boundary.json_value(target.read_text(encoding="utf-8"))) or {}
    assert sent["name"] == "題材" and sent["text"] == run_report.render(record(False))
    always = RunSettings(notify=("tee", str(target)), notify_always=True)
    assert agent_run.notify(tmp_path, record(True), always) == (True, "送った")


def test_a_notice_that_fails_is_told_and_does_not_raise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    failing = RunSettings(notify=("sh", "-c", "echo 届かない >&2; exit 5"))
    assert agent_run.notify(tmp_path, record(False), failing) == (False, "失敗した(終了コード 5): 届かない")
    absent = agent_run.notify(tmp_path, record(False), RunSettings(notify=("no-such-notifier",)))
    assert absent is not None and absent[0] is False and "no-such-notifier" in absent[1]
    monkeypatch.setattr(agent_run, "NOTIFY_SECONDS", 0.5)
    late = agent_run.notify(tmp_path, record(False), RunSettings(notify=("sleep", "60")))
    assert late is not None and late[0] is False


def entered(repo: lab.Repo, env: dict[str, str], *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return repo.mad("run", *args, extra_env=env, stdin=stdin)


def test_the_entry_records_reports_and_returns_the_verdict(bare: lab.Repo) -> None:
    env = unattended.agent(bare, {}, commit=False)
    (bare.path.parent / "job.txt").write_text("題材の指示\n続き", encoding="utf-8")
    log = bare.path.parent / "runs.jsonl"
    notify = f"sh -c {shlex.quote('echo だめ >&2; exit 1')}"
    failed = entered(bare, env, "--file", "../job.txt", "--log", "../runs.jsonl", "--notify", notify)
    assert failed.returncode == 1 and failed.stdout.startswith(
        "不合格: 題材の指示\n止まった場所: 成果\n理由: 変更が1つも無い"
    )
    assert (
        failed.stdout.endswith(f"通知: 失敗した(終了コード 1): だめ\n記録: {log}\n")
        and "通知: 失敗した" in failed.stderr
    )
    passed = entered(bare, unattended.agent(bare, unattended.GOOD), "--file", "-", "--json", stdin="標準入力の指示")
    data = boundary.table(boundary.json_value(passed.stdout)) or {}
    assert (
        passed.returncode == 0 and data["ok"] is True and data["name"] == "標準入力の指示" and data["notified"] is None
    )
    assert [found.name for found in run_report.read(log).records] == ["題材の指示"]
    assert [found.name for found in run_report.read(bare.path / ".git" / "mad-runs.jsonl").records] == [
        "標準入力の指示"
    ]


@pytest.mark.parametrize(
    "arguments",
    [
        ("run",),
        ("run", "x", "--file", "y"),
        ("run", ""),
        ("run", "--file", "no-such-file"),
        ("run", "x", "--max-turns", "0"),
        ("run", "x", "--max-turns", "1.5"),
        ("run", "x", "--max-budget-usd", "nan"),
        ("run", "x", "--timeout", "soon"),
        ("run", "x", "--notify", "'open"),
        ("run", "x", "--log", "no/such/place.jsonl"),
        ("report", "--days", "0"),
        ("report", "--since", "昨日"),
        ("report", "--since", "2026-01-01", "--days", "3"),
        ("report", "--log", "no-such-log"),
        ("report", "--days", "99999999999"),
    ],
)
def test_wrong_arguments_end_with_two(
    arguments: tuple[str, ...], bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(bare.path)
    monkeypatch.setenv(agent_run.COMMAND_VARIABLE, "touch started")
    try:
        code = cli.main(list(arguments))
    except SystemExit as error:
        code = error.code
    assert code == 2 and not (bare.path / "started").exists()


def test_arguments_win_over_the_declared_settings() -> None:
    declared = RunSettings(9, 9.0, 9.0, 9.0, ("a",), ("b",), False)
    assert cli.run_settings(cli.options(["run", "x"]), declared) == declared
    given = ["run", "x", "--max-turns", "1", "--max-budget-usd", "2", "--timeout", "3", "--notify", "c d"]
    assert cli.run_settings(cli.options([*given, "--notify-always"]), declared) == RunSettings(
        1, 2.0, 3.0, 9.0, ("a",), ("c", "d"), True
    )


def test_the_places_to_run_are_chosen_by_arguments_over_the_declared_settings() -> None:
    declared = RunSettings(worktree=True, isolate="systemd")
    assert cli.run_settings(cli.options(["run", "x", "--branch", "b"]), declared) == declared
    given = cli.options(["run", "x", "--no-worktree", "--isolate", "none"])
    assert cli.run_settings(given, declared) == RunSettings()
    asked = cli.options(["run", "x", "--worktree", "--isolate", "systemd", "--branch", "b"])
    assert cli.run_settings(asked, RunSettings()) == declared and asked.branch == "b"
    for words in (["--branch", "b"], ["--branch", "b", "--no-worktree"]):
        with pytest.raises(ConfigError, match="直し方: --worktree も付ける"):
            cli.run_settings(cli.options(["run", "x", *words]), RunSettings())


def test_the_unresolved_file_is_the_one_the_stop_hook_writes(bare: lab.Repo) -> None:
    assert agent_run.unresolved_text(bare.path) == ""
    stop.note_unresolved(bare.path, stop.Problem("checks:types", "型が合わない"), 4)
    text = agent_run.unresolved_text(bare.path)
    assert agent_run.newly_unresolved("", text) == ("checks:types: 型が合わない",)


def test_worktrees_share_one_run_log(bare: lab.Repo) -> None:
    other = bare.path.parent / "other"
    bare.must("git", "worktree", "add", "-q", str(other))
    assert run_report.default_log(other) == run_report.default_log(bare.path) == bare.path / ".git" / "mad-runs.jsonl"
    assert gitio.git_dir(other) != gitio.git_dir(bare.path)
