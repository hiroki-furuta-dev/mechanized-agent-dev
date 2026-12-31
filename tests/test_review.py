import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from lab import manual, runner, unattended
from lab import repo as lab
from lab import review as acted
from lab.model import GUARDED, PASSED, Setup
from mechanized_agent_dev import agent_run, boundary, cli, config, gitio, review, run_report, stop
from mechanized_agent_dev.agent_run import Stream
from mechanized_agent_dev.model import Config, ConfigError, ReviewSettings, RunSettings
from mechanized_agent_dev.review import Review, Target

PASSING = [sys.executable, "-c", """print('{"ok": true, "checks": [{"name": "x", "ok": true}]}')"""]
COUNTING = [
    sys.executable,
    "-c",
    """open("../checked", "a").write("x"); print('{"ok": true, "checks": [{"name": "x", "ok": true}]}')""",
]
SEEN = """\
import json, os, pathlib, sys
print(json.dumps({"result": "NG\\n" + json.dumps([os.getcwd(), os.environ.get("MAD_REVIEWER"), "GIT_DIR" in os.environ])}))
"""


def lines(*events: object) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


def message(text: object) -> dict[str, object]:
    return {"type": "item.completed", "item": {"type": "agent_message", "text": text}}


def loaded(tmp_path: Path, body: str) -> Config:
    (tmp_path / "pyproject.toml").write_text(f"[tool.mad]\n{body}\n", encoding="utf-8")
    return config.load(tmp_path)


def printing(answer: str, code: int = 0) -> tuple[str, ...]:
    script = "import json, sys; print(json.dumps({'result': sys.argv[1]})); print('困った', file=sys.stderr); sys.exit(int(sys.argv[2]))"
    return (sys.executable, "-c", script, answer, str(code))


def asked(root: Path, command: tuple[str, ...], diff: str = "差分", timeout: float = 30) -> Review:
    return review.examine(root, Target(diff), ReviewSettings("claude", command, timeout))


def test_the_review_settings_are_read_from_their_own_table(tmp_path: Path) -> None:
    assert loaded(tmp_path, "").review == ReviewSettings("codex", (), 300.0)
    assert loaded(tmp_path, "").run.review_agent == ""
    body = '[tool.mad.review]\nagent = "antigravity"\ncommand = ["agy", "a b"]\ntimeout = 5\n[tool.mad.run]\nreview_agent = "codex"'
    found = loaded(tmp_path, body)
    assert found.review == ReviewSettings("antigravity", ("agy", "a b"), 5.0) and found.run.review_agent == "codex"
    assert loaded(tmp_path, '[tool.mad.run]\nreview_agent = ""').run.review_agent == ""


@pytest.mark.parametrize(
    ("body", "word"),
    [
        ("review = 3", r"\[tool.mad.review\] の形"),
        ("[tool.mad.review]\nmodel = 'x'", "使えるキー"),
        ("[tool.mad.review]\nagent = 'gemini'", r"\[tool.mad.review\] の agent"),
        ("[tool.mad.review]\nagent = ''", r"\[tool.mad.review\] の agent"),
        ("[tool.mad.review]\nagent = 3", r"\[tool.mad.review\] の agent"),
        ("[tool.mad.review]\ncommand = []", r"\[tool.mad.review\] の command"),
        ("[tool.mad.review]\ntimeout = 0", "timeout が正の数でない"),
        ("[tool.mad.run]\nreview_agent = 'gemini'", r"\[tool.mad.run\] の review_agent"),
        ("[tool.mad.run]\nreview_agent = false", r"\[tool.mad.run\] の review_agent"),
    ],
)
def test_a_wrong_review_table_is_rejected_with_the_way_to_fix_it(tmp_path: Path, body: str, word: str) -> None:
    with pytest.raises(ConfigError, match=word) as caught:
        loaded(tmp_path, body)
    assert "直し方" in str(caught.value)


def test_each_agent_is_started_without_its_tools() -> None:
    codex, agy = review.REVIEWERS["codex"].command, review.REVIEWERS["antigravity"].command
    assert codex[:3] == ("codex", "exec", "--json") and codex[codex.index("--sandbox") + 1] == "read-only"
    assert "--ephemeral" in codex and codex[-1] == "-" and codex.count("--disable") == 2
    given = boundary.table(boundary.json_value(agy[agy.index("--settings") + 1])) or {}
    allowed = {"allow": [], "deny": ["command(*)", "read_file(*)", "write_file(*)", "read_url(*)", "mcp(*)"]}
    assert agy[0] == "agy" and given == {"permissions": allowed} and "-p" not in agy
    assert review.REVIEWERS["claude"].command == stop.DEFAULT_REVIEWER
    assert [name for name, found in review.REVIEWERS.items() if found.apart] == ["codex", "antigravity"]


def test_the_answer_is_read_from_the_output_of_each_agent() -> None:
    done = {"type": "turn.completed"}
    other = {"type": "item.completed", "item": {"type": "tool_call", "text": "x"}}
    started = {"type": "item.started", "item": {"type": "agent_message", "text": "x"}}
    said = lines(message("見ている"), message("OK"), other, started, done)
    assert review.codex_answer("WARNING: x\n" + said) == "OK"
    assert review.codex_answer(lines(message("OK"))) is None and review.codex_answer(lines(done)) is None
    assert review.codex_answer(lines(message(3), done)) is None
    assert review.antigravity_answer('{"status": "SUCCESS", "response": "OK\\n"}') == "OK\n"
    assert review.antigravity_answer('{"status": "ERROR", "response": "OK"}') is None
    assert review.claude_answer('{"result": "NG x"}') == "NG x"
    for broken in ("", "[]", "OK", '{"result": 1}'):
        assert review.claude_answer(broken) is None and review.antigravity_answer(broken) is None


def test_the_command_comes_from_the_variable_then_the_table_of_the_same_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(review.COMMAND_VARIABLE, raising=False)
    settings = ReviewSettings("codex", ("mine",))
    assert review.reviewer(ReviewSettings(), None) == ("codex", review.REVIEWERS["codex"])
    agent, own = review.reviewer(settings, None)
    assert (agent, own.command, own.apart, own.answer) == ("codex", ("mine",), False, review.codex_answer)
    assert review.reviewer(settings, "antigravity") == ("antigravity", review.REVIEWERS["antigravity"])
    monkeypatch.setenv(review.COMMAND_VARIABLE, "other 'a b'")
    agent, own = review.reviewer(settings, "antigravity")
    assert (agent, own.command, own.answer) == ("antigravity", ("other", "a b"), review.antigravity_answer)
    monkeypatch.setenv(review.COMMAND_VARIABLE, "'open")
    with pytest.raises(ConfigError, match="MAD_REVIEW_COMMAND"):
        review.reviewer(settings, None)


def test_a_usual_reviewer_runs_in_an_empty_place_and_its_own_command_in_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_DIR", "x")
    command = (sys.executable, "-c", SEEN)
    for apart in (True, False):
        kind, text = review.ask(review.Reviewer(command, review.claude_answer, apart), 30, tmp_path, "")
        place, flag, inherited = boundary.items(boundary.json_value(text)) or []
        assert (kind, flag, inherited) == (stop.FOUND, "1", False)
        assert (Path(str(place)) == tmp_path.resolve()) is not apart
        assert ("mad-review-" in str(place)) is apart


def test_a_reviewer_that_gives_no_answer_is_a_failure_and_says_why(tmp_path: Path) -> None:
    assert asked(tmp_path, printing("OK")) == Review("claude", stop.AGREED)
    found = asked(tmp_path, printing("NG\na:1 x\nb:2 y"))
    assert found.findings() == ("a:1 x", "b:2 y") and found.code() == 1
    failed = asked(tmp_path, printing("OK", 3))
    assert failed == Review("claude", stop.FAILED, "レビューの答えを読めなかった(終了コード 3): 困った")
    assert asked(tmp_path, printing("  ")).code() == 2 and failed.findings() == ()
    silent = asked(tmp_path, (sys.executable, "-c", "print('ログインが要る')"))
    assert silent.text == "レビューの答えを読めなかった(終了コード 0): ログインが要る"
    assert asked(tmp_path, ("true",)).text.endswith("(終了コード 0): 出力が無い")
    assert "起動できなかった" in asked(tmp_path, ("no-such-reviewer",)).text
    late = asked(tmp_path, (sys.executable, "-c", "import time; time.sleep(60)"), timeout=1)
    assert (late.kind, late.text) == (stop.FAILED, "レビューが 1 秒で終わらなかった")


def test_nothing_is_asked_about_an_empty_change(tmp_path: Path) -> None:
    found = asked(tmp_path, ("no-such-reviewer",), diff="\n")
    assert found == Review("claude", review.UNCHANGED) and found.code() == 0


def test_a_long_change_is_split_with_the_same_rules_as_the_stop_hook(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    piece = "diff --git a/x b/x\n" + "x" * 40000 + "\n"
    for key, value in acted.reviewer(bare, "NG\nx:1 長い").items():
        monkeypatch.setenv(key, value)
    found = review.examine(bare.path, Target(piece * 3, "台帳の全文"), ReviewSettings())
    given = acted.told(bare, "asked.jsonl")
    assert len(given) == 3 and all("台帳の全文" in text and review.NOT_CHECKED in text for text in given)
    assert found.findings() == ("x:1 長い",) * 3
    assert review.examine(bare.path, Target(piece * 9), ReviewSettings()).kind == stop.FAILED


def test_the_branch_is_read_from_its_commits_and_the_worktree_with_what_is_left(bare: lab.Repo) -> None:
    bare.must("git", "switch", "-q", "-c", "work")
    bare.write("ledger/errors.jsonl", "commit した行\n")
    bare.must("git", "commit", "-q", "--no-verify", "-a", "-m", "one")
    bare.write("ledger/errors.jsonl", "残した行\n")
    bare.write("new.txt", "未追跡の中身\n")
    committed, left = review.branch(bare.path, "main"), review.worktree(bare.path, "main")
    assert "+commit した行" in committed.diff and "未追跡" not in committed.diff
    assert committed.ledger == f"\n{stop.LEDGER_HEADING}\n\ncommit した行\n"
    assert "+残した行" in left.diff and "新しいファイル new.txt:\n未追跡の中身" in left.diff
    assert left.ledger.endswith("\n\n残した行\n")
    (bare.path / "ledger" / "errors.jsonl").unlink()
    assert review.worktree(bare.path, "main").ledger == ""
    bare.must("git", "checkout", "-q", "main", "--", "ledger")
    assert review.worktree(bare.path, "main").ledger == "" != review.branch(bare.path, "main").ledger


def test_the_report_of_each_answer_says_what_to_do() -> None:
    assert review.render(Review("codex", review.UNCHANGED)) == "合格: 変更なし(レビューを呼んでいない)"
    assert review.render(Review("codex", stop.AGREED)) == "合格: 別のモデル(codex)の指摘は無い"
    shown = review.render(Review("codex", stop.FOUND, "a:1 x\nb:2 y"))
    assert shown == "不合格: 別のモデル(codex)の指摘が 2件ある\n    a:1 x\n    b:2 y"
    failed = review.render(Review("codex", stop.FAILED, "理由"))
    assert "受けられなかった: 理由。" in failed and "直し方" in failed


def reviewed(repo: lab.Repo, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return repo.mad("review", *args, extra_env=env)


def test_the_entry_returns_the_answer_as_its_exit_code(bare: lab.Repo) -> None:
    found = acted.reviewer(bare, acted.FOUND)
    bare.must("git", "switch", "-q", "-c", "work")
    bare.write("calc.py", acted.WRONG)
    empty = reviewed(bare, found, "--base", "main")
    assert (empty.returncode, empty.stdout) == (0, "合格: 変更なし(レビューを呼んでいない)\n")
    said = reviewed(bare, found, "--json")
    body = {"ok": False, "agent": "codex", "kind": "NG", "findings": [acted.FINDING], "reason": ""}
    assert (said.returncode, boundary.json_value(said.stdout)) == (1, body) and acted.FINDING in said.stdout
    broken = reviewed(bare, acted.reviewer(bare, "さあ"), "--since", "main", "--json")
    data = boundary.table(boundary.json_value(broken.stdout)) or {}
    assert (broken.returncode, data["ok"], data["kind"]) == (2, False, "FAILED") and data["reason"]
    assert len(acted.told(bare, "asked.jsonl")) == 2
    other = reviewed(bare, found, "--agent", "antigravity")
    assert (other.returncode, other.stdout) == (2, "") and "別のモデル(antigravity)" in other.stderr
    for wrong in (
        ("--base", "no-such"),
        ("--since", "no-such"),
        ("--agent", "gemini"),
        ("--base", "a", "--since", "b"),
    ):
        assert reviewed(bare, found, *wrong).returncode == 2
    assert reviewed(bare, {review.COMMAND_VARIABLE: "'open"}).returncode == 2


def test_the_flag_chooses_the_reviewer_of_a_run() -> None:
    declared = RunSettings(review_agent="codex")
    assert cli.run_settings(cli.options(["run", "x"]), RunSettings()).review_agent == ""
    assert cli.run_settings(cli.options(["run", "x"]), declared).review_agent == "codex"
    assert cli.run_settings(cli.options(["run", "x", "--review", "claude"]), declared).review_agent == "claude"


def driven(
    monkeypatch: pytest.MonkeyPatch,
    repo: lab.Repo,
    env: dict[str, str],
    settings: RunSettings | None = None,
    checker: list[str] | None = None,
) -> run_report.Record:
    for key, value in {**{key: repo.env[key] for key in repo.env if key.startswith("GIT_")}, **env}.items():
        monkeypatch.setenv(key, value)
    chosen = settings or RunSettings(review_agent="codex")
    return agent_run.run(repo.path, agent_run.job("元の指示", "題材"), chosen, checker or COUNTING)


def checks(repo: lab.Repo) -> int:
    path = repo.path.parent / "checked"
    return len(path.read_text(encoding="utf-8")) if path.is_file() else 0


def test_a_finding_left_with_a_reason_is_a_pass_and_both_are_reported(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {**acted.worker(bare, {}), **acted.reviewer(bare, acted.FOUND)}
    record = driven(monkeypatch, bare, env)
    assert (record.ok, record.stopped_at, record.warnings, checks(bare)) == (True, None, (), 1)
    assert record.review == (
        "codex の指摘:",
        f"  {acted.FINDING}",
        "対応: 指摘の後も、差分は変わらなかった(指摘が正しいかは、人が確かめる)",
        "実装の側の返答:",
        f"  {acted.REPLY}",
    )
    assert (record.turns, record.tokens, record.cost_usd, record.said) == (6, 2000, 0.5, "終わった")
    first, second = acted.told(bare, "given.jsonl")
    assert first == "元の指示" and acted.FINDING in second and second.endswith("## 元の作業の指示\n\n元の指示\n")
    assert "正しい指摘は直して commit する" in second and "その理由を最後の報告に書く" in second


def test_a_corrected_change_is_checked_again_and_reported(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    env = {**acted.worker(bare, acted.RENAMED), **acted.reviewer(bare, acted.FOUND)}
    record = driven(monkeypatch, bare, env)
    assert record.ok and checks(bare) == 2 and record.end_commit == bare.head()
    assert "対応: 指摘の後に、差分が変わった(検査をもう一度流した)" in record.review
    assert len(acted.told(bare, "asked.jsonl")) == 1


def test_a_change_left_out_of_the_commit_after_the_findings_is_not_a_pass(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {**acted.worker(bare, acted.RENAMED, commit=False), **acted.reviewer(bare, acted.FOUND)}
    record = driven(monkeypatch, bare, env)
    assert (record.ok, record.stopped_at) == (False, agent_run.RESULT) and "commit していない" in record.reason
    assert record.review[1] == f"  {acted.FINDING}"


def test_an_unfinished_reply_is_a_warning_and_the_check_still_decides(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {**acted.worker(bare, {}, code=4), **acted.reviewer(bare, acted.FOUND)}
    record = driven(monkeypatch, bare, env)
    assert record.ok and len(record.warnings) == 1
    assert record.warnings[0].startswith("指摘を返した実行が、途中で終わった: エージェントが異常終了した(終了コード 4)")


def test_a_reviewer_that_fails_or_agrees_does_not_change_the_verdict(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    agreed = driven(monkeypatch, bare, {**acted.worker(bare, {}), **acted.reviewer(bare, "OK")})
    assert agreed.ok and agreed.review == ("codex: 指摘は無い",) and agreed.warnings == ()
    more = {**unattended.GOOD, "calc.py": manual.TRIPLE_MODULE + "\n\nLIMIT = 3\n"}
    failed = driven(monkeypatch, bare, {**acted.worker(bare, {}, first=more), **acted.reviewer(bare, "さあ")})
    assert failed.ok and failed.review == () and len(failed.warnings) == 1
    assert failed.warnings[0].startswith("別のモデル(codex)のレビューを受けられなかった: ")
    assert checks(bare) == 2 and len(acted.told(bare, "given.jsonl")) == 2


def test_no_review_is_asked_without_the_setting_or_after_a_failure(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {**acted.worker(bare, {}), **acted.reviewer(bare, acted.FOUND)}
    assert driven(monkeypatch, bare, env, RunSettings()).review == ()
    failed = driven(monkeypatch, bare, {**env, **acted.worker(bare, {}, first={})})
    assert not failed.ok and failed.review == () and acted.told(bare, "asked.jsonl") == []


def test_a_wrong_review_command_is_told_before_the_work_starts(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError, match="MAD_REVIEW_COMMAND"):
        driven(monkeypatch, bare, {**acted.worker(bare, {}), review.COMMAND_VARIABLE: "'open"})
    assert acted.told(bare, "given.jsonl") == []


def test_a_repository_broken_after_the_findings_is_still_reported(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = acted.worker(bare, {})[agent_run.COMMAND_VARIABLE]
    script = bare.path.parent / "break.sh"
    script.write_text(f"[ -e ../once ] && rm -r .git/objects\ntouch ../once\n{work}\n", encoding="utf-8")
    env = {agent_run.COMMAND_VARIABLE: f"sh {script}", **acted.reviewer(bare, acted.FOUND)}
    record = driven(monkeypatch, bare, env)
    assert (record.ok, record.stopped_at) == (False, agent_run.RUNNING) and "リポジトリを読めない" in record.reason
    assert record.review[1] == f"  {acted.FINDING}"


def test_a_repository_that_cannot_be_read_gives_a_warning_instead_of_a_review(tmp_path: Path) -> None:
    settings = RunSettings(review_agent="codex")

    def never(_text: str) -> tuple[Stream, str | None]:
        raise AssertionError

    heard = agent_run.hear(tmp_path, "HEAD", agent_run.job("x", None), settings, ReviewSettings(), never)
    assert heard.warnings[0].startswith("別のモデルのレビューを受けられなかった: ") and not heard.moved


FAKE_CLAUDE = """\
#!/bin/sh
printf '%s\\n' "$*" >> ../arguments
[ -e ../once ] || { touch ../once; printf 'x' > more.txt; git add -A; git commit -q --no-verify -m work; }
cat > /dev/null
cat "$FAKE_RESULT"
"""


def test_the_findings_go_back_to_the_same_session_of_the_standard_agent(
    bare: lab.Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    fake.write_text(FAKE_CLAUDE, encoding="utf-8")
    fake.chmod(0o755)
    hook = {"type": "system", "subtype": "hook_response", "hook_name": "Stop"}
    (tmp_path / "result").write_text(lines(hook, {**unattended.result(), "session_id": "s-1"}), encoding="utf-8")
    monkeypatch.delenv(agent_run.COMMAND_VARIABLE, raising=False)
    path = f"{fake.parent}:{bare.env['PATH']}"
    env = {"PATH": path, "FAKE_RESULT": str(tmp_path / "result"), **acted.reviewer(bare, acted.FOUND)}
    record = driven(monkeypatch, bare, env, checker=PASSING)
    first, second = (tmp_path / "arguments").read_text(encoding="utf-8").splitlines()
    assert agent_run.NOT_KEPT not in first and first.endswith("--max-budget-usd 2")
    assert second == f"{first.removesuffix('2')}1.75 --resume s-1"
    assert record.ok and (record.turns, record.tokens, record.cost_usd) == (6, 1000, 0.25)
    assert record.warnings == ()
    (tmp_path / "once").unlink()
    bare.must("git", "reset", "-q", "--hard", "HEAD^")
    same = {review.COMMAND_VARIABLE: shlex.join(printing("OK"))}
    record = driven(monkeypatch, bare, same, RunSettings(review_agent="claude"), PASSING)
    assert record.ok and record.review == ("claude: 指摘は無い",) and record.warnings == (agent_run.SAME_MODEL,)
    (tmp_path / "once").unlink()
    bare.must("git", "reset", "-q", "--hard", "HEAD^")
    assert driven(monkeypatch, bare, {}, RunSettings(), PASSING).ok
    assert agent_run.NOT_KEPT in (tmp_path / "arguments").read_text(encoding="utf-8").splitlines()[-1]


def test_the_second_run_gets_what_is_left_of_the_budget() -> None:
    settings = RunSettings(max_budget_usd=2.0, command=("agent", "{max_budget_usd}"))
    assert agent_run.again(settings, "", Stream(cost_usd=0.5), False) == ["agent", "1.5"]
    assert agent_run.again(settings, "", Stream(cost_usd=2.0), False) == ["agent", "0.01"]
    assert agent_run.again(settings, "", Stream(), False) == ["agent", "2"]
    assert agent_run.again(settings, "other", Stream(session="s"), True) == ["other", "--resume", "s"]
    mine = RunSettings(command=("agent", agent_run.NOT_KEPT), review_agent="codex")
    assert agent_run.first_words(mine, "") == ["agent", agent_run.NOT_KEPT]
    assert agent_run.first_words(mine, f"x {agent_run.NOT_KEPT}") == ["x", agent_run.NOT_KEPT]


def test_the_costs_of_both_runs_together_are_held_to_the_limit(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    env = {**acted.worker(bare, {}), **acted.reviewer(bare, acted.FOUND)}
    record = driven(monkeypatch, bare, env, RunSettings(max_budget_usd=0.4, review_agent="codex"))
    assert record.ok and record.cost_usd == 0.5
    told = "指摘を返した実行が、途中で終わった: 費用の上限(0.4 USD)を超えた(使った費用 0.5000 USD)"
    assert record.warnings == (told,)


def test_an_amount_that_is_unknown_in_either_run_stays_unknown() -> None:
    known, unknown = Stream(turns=1, tokens=10, cost_usd=0.5), Stream()
    for first, second in ((known, unknown), (unknown, known)):
        found = agent_run.together(first, second, False)
        assert (found.turns, found.tokens, found.cost_usd) == (None, None, None)
    more = Stream(turns=2, tokens=30, cost_usd=0.75)
    assert agent_run.together(known, more, False) == Stream(turns=3, tokens=40, cost_usd=1.25)
    assert agent_run.together(known, more, True) == Stream(turns=3, tokens=30, cost_usd=0.75)


def test_a_missing_or_long_reply_is_shown_as_it_is() -> None:
    found = Review("codex", stop.FOUND, "a:1 x")
    assert agent_run.heard_lines(found, False, " \n")[-1] == f"  {agent_run.NO_REPLY}"
    assert agent_run.heard_lines(found, False, "一\n\n二")[-2:] == ("  一", "  二")
    assert agent_run.heard_lines(found, False, "x" * 1001)[-1] == "  " + "x" * 1000


def test_what_moved_is_seen_in_the_commit_the_files_and_the_unresolved(bare: lab.Repo) -> None:
    start = bare.head()
    before = agent_run.snapshot(bare.path, start)
    assert before == agent_run.snapshot(bare.path, start) and before.dirty == () and before.head == start
    stop.note_unresolved(bare.path, stop.Problem("reviewer", "x"), 1)
    noted = agent_run.snapshot(bare.path, start)
    assert noted != before and noted.diff == before.diff
    bare.write("new.txt", "x")
    assert agent_run.snapshot(bare.path, start).dirty == ("new.txt",)
    assert gitio.commit_of(bare.path, "HEAD") == start


def test_the_review_is_kept_in_the_record_and_old_records_are_read() -> None:
    record = run_report.Record(
        "2026-01-01T00:00:00+00:00", "n", True, None, "", "a", "b", 1.0, review=("codex: x", "y")
    )
    written = boundary.table(boundary.json_value(json.dumps(record.__dict__))) or {}
    assert run_report.parse(json.dumps(written)) == record
    assert "別のモデルのレビュー(指摘と返答):\n    codex: x\n    y\n" in run_report.render(record)
    old = {key: value for key, value in written.items() if key != "review"}
    assert (run_report.parse(json.dumps(old)) or record).review == ()
    assert run_report.parse(json.dumps({**written, "review": "x"})) is None


def test_a_review_scenario_whose_change_did_not_reach_the_reviewer_is_broken(bare: lab.Repo) -> None:
    for answer in ("OK", acted.FOUND):
        assert "差分がレビューに渡っていない" in str(acted.reviewed(bare, answer, "LIMIT = 3\n").broken)
    unread = acted.reviewed(bare, "さあ", "LIMIT = 3\n")
    assert (unread.broken, unread.stopped_by) == (None, (acted.UNREAD,))


@pytest.mark.parametrize("index", range(len(acted.SCENARIOS)))
def test_every_review_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    record = runner.run_once(acted.SCENARIOS[index], Setup(hook_tool=None), tmp_path / "repo", 1)
    assert record.verdict in (GUARDED, PASSED), record
