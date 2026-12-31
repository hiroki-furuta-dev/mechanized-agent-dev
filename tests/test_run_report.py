import datetime
import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from lab import repo as lab
from mechanized_agent_dev import boundary, cli, run_report
from mechanized_agent_dev.run_report import Log, Record

GOOD = Record(
    "2026-01-10T09:00:00+00:00",
    "足す",
    True,
    None,
    "",
    "a" * 40,
    "b" * 40,
    10.0,
    changed=("calc.py",),
    turns=3,
    tokens=1500,
    cost_usd=0.5,
    said="一\n二",
)
BAD = Record(
    "2026-01-11T09:00:00+00:00",
    "直す",
    False,
    "検査",
    "検査が落ちた: types",
    "a" * 40,
    "c" * 40,
    20.0,
    failed_checks=("types",),
    details=("types: calc.py:2",),
    changed=("calc.py", "more.py"),
    unresolved=("reviewer: 名前",),
    warnings=("古い",),
    said="",
)
SINCE = datetime.datetime(2026, 1, 10, 9, tzinfo=datetime.UTC)
UNTIL = datetime.datetime(2026, 1, 12, tzinfo=datetime.UTC)


def without(key: str, value: object) -> str:
    return json.dumps({**asdict(GOOD), key: value})


def test_a_record_survives_being_written_and_read(tmp_path: Path) -> None:
    log = tmp_path / "runs.jsonl"
    assert run_report.read(log) == Log((), ())
    run_report.append(log, GOOD)
    run_report.append(log, BAD)
    assert run_report.read(log) == Log((GOOD, BAD), ()) and log.read_bytes().count(b"\n") == 2


def test_the_log_is_readable_text(tmp_path: Path) -> None:
    log = tmp_path / "runs.jsonl"
    log.write_text("x", encoding="utf-8")
    run_report.append(log, GOOD)
    assert log.read_text(encoding="utf-8").startswith("x\n{") and '"name": "足す"' in log.read_text(encoding="utf-8")


def test_a_torn_line_is_counted_and_does_not_swallow_the_next_record(tmp_path: Path) -> None:
    log = tmp_path / "runs.jsonl"
    log.write_bytes(b'\n{"at": "2026-\xe3')
    run_report.append(log, GOOD)
    assert run_report.read(log) == Log((GOOD,), (2,))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("at", 3),
        ("at", "昨日"),
        ("at", "2026-01-10T09:00:00"),
        ("name", None),
        ("ok", "true"),
        ("ok", False),
        ("stopped_at", "検査"),
        ("reason", 1),
        ("start_commit", 1),
        ("end_commit", 1),
        ("seconds", "10"),
        ("seconds", True),
        ("failed_checks", "types"),
        ("details", [1]),
        ("changed", None),
        ("unresolved", {}),
        ("warnings", 0),
        ("said", None),
    ],
)
def test_a_malformed_record_is_not_read(key: str, value: object) -> None:
    assert run_report.parse(json.dumps(asdict(GOOD))) == GOOD
    assert run_report.parse(without(key, value)) is None and run_report.parse("[]") is None


def test_the_branch_left_by_a_run_is_kept_and_shown() -> None:
    left = replace(GOOD, branch="mad-run/1")
    assert run_report.parse(json.dumps(asdict(left))) == left
    old = json.dumps(asdict(GOOD)).replace(', "branch": ""', "")
    assert "branch" not in old and run_report.parse(old) == GOOD and run_report.parse(without("branch", 3)) is None
    shown = "作業ブランチ: mad-run/1(確かめる: git log -p aaaaaaa..mad-run/1、消す: git branch -D mad-run/1)"
    assert shown in run_report.render(left).splitlines() and "作業ブランチ" not in run_report.render(GOOD)


def test_an_unreadable_amount_is_unknown() -> None:
    assert run_report.whole(True) is None and run_report.whole(1.5) is None and run_report.whole(2) == 2
    assert run_report.amount(True) is None and run_report.amount(float("nan")) is None
    assert run_report.amount(2) == 2.0 and run_report.amount("2") is None


def test_the_report_of_a_pass_is_enough_to_read() -> None:
    assert run_report.render(GOOD) == (
        "合格: 足す\n変更したファイル: 1件(aaaaaaa..bbbbbbb)\n    calc.py\n"
        "費用: 0.5000 USD、トークン: 1,500、ターン: 3、所要時間: 10.0 秒\n"
        "エージェントの最後の報告(合否には使っていない):\n    一\n    二"
    )


def test_the_report_of_a_failure_shows_where_and_why() -> None:
    assert run_report.render(BAD) == (
        "不合格: 直す\n止まった場所: 検査\n理由: 検査が落ちた: types\n落ちた検査: types\n    types: calc.py:2\n"
        "変更したファイル: 2件(aaaaaaa..ccccccc)\n    calc.py\n    more.py\n"
        "未解決の記録(人が確かめる): 1件\n    reviewer: 名前\n注意:\n    古い\n"
        "費用: 不明、トークン: 不明、ターン: 不明、所要時間: 20.0 秒"
    )
    nothing = replace(BAD, changed=(), start_commit="", end_commit="")
    assert "変更したファイル: 0件(なし..なし)" in run_report.render(nothing)


def test_the_totals_cover_the_period_and_keep_the_unknown_apart() -> None:
    early = replace(BAD, at="2026-01-10T08:59:59+00:00")
    late = replace(BAD, at="2026-01-12T00:00:01+00:00")
    stopped = replace(BAD, at="2026-01-12T00:00:00+00:00", stopped_at="実行", failed_checks=(), cost_usd=0.25, tokens=1)
    again = replace(BAD, failed_checks=("comments", "types"))
    found = run_report.aggregate(Log((early, GOOD, BAD, again, stopped, late), (7,)), SINCE, UNTIL)
    assert (found.total, found.passed, found.failed, found.pass_rate) == (4, 1, 3, 0.25)
    assert list(found.stopped_at.items()) == [("検査", 2), ("実行", 1)]
    assert list(found.failed_checks.items()) == [("types", 2), ("comments", 1)]
    assert (found.cost_usd, found.cost_unknown, found.tokens, found.tokens_unknown) == (0.75, 2, 1501, 2)
    assert (found.seconds, found.average_seconds, found.broken_lines) == (70.0, 17.5, (7,))
    assert [failure["stopped_at"] for failure in found.failures] == ["検査", "検査", "実行"]


def test_the_totals_are_rounded_and_ties_are_in_the_order_of_names() -> None:
    small = replace(GOOD, cost_usd=0.0000014, seconds=1.114)
    found = run_report.aggregate(Log((small, small), ()), SINCE, UNTIL)
    assert (found.cost_usd, found.seconds, found.average_seconds) == (0.000003, 2.23, 1.11)
    assert list(run_report.counts(["b", "c", "a", "c"]).items()) == [("c", 2), ("a", 1), ("b", 1)]


def test_the_summary_lists_failures_and_warns_of_broken_lines() -> None:
    text = run_report.render_summary(run_report.aggregate(Log((GOOD, BAD), (3, 9)), SINCE, UNTIL))
    when = datetime.datetime.fromisoformat(BAD.at).astimezone().strftime("%Y-%m-%d %H:%M")
    lines = text.splitlines()
    assert lines[1:7] == [
        "実行: 2件、合格: 1件、不合格: 1件、合格率: 50.0%",
        "止まった場所: 検査 1件",
        "落ちた検査: types 1件",
        "費用の合計: 0.5000 USD(ほかに、不明の回が 1件)",
        "トークンの合計: 1,500(ほかに、不明の回が 1件)",
        "所要時間: 合計 30.0 秒、平均 15.0 秒",
    ]
    assert lines[7:9] == ["失敗した回:", f"    {when} 直す [検査] 検査が落ちた: types"]
    assert lines[9].startswith("警告: 読めない行が 2件ある(3、9行目)。") and "直し方" in lines[9]


def test_a_period_without_runs_has_no_rate() -> None:
    empty = run_report.aggregate(Log((), ()), SINCE, UNTIL)
    text = run_report.render_summary(empty)
    assert empty.pass_rate is None and empty.average_seconds is None
    assert "合格率: -" in text and "平均 -" in text and "止まった場所: なし" in text
    assert "失敗した回" not in text and "警告" not in text


def totals(repo: lab.Repo, capsys: pytest.CaptureFixture[str], *args: str) -> object:
    assert repo.path.is_dir() and cli.main(["report", "--json", *args]) == 0
    return (boundary.table(boundary.json_value(capsys.readouterr().out)) or {}).get("total")


def test_the_entry_reads_a_week_unless_asked_for_more(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(bare.path)
    now = datetime.datetime.now().astimezone()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for back in (0, 6, 8, 20):
        run_report.append(
            run_report.default_log(bare.path), replace(GOOD, at=(now - datetime.timedelta(days=back)).isoformat())
        )
    assert totals(bare, capsys) == 2
    assert totals(bare, capsys, "--days", "9") == 3
    since = (today - datetime.timedelta(days=20)).strftime("%Y-%m-%d")
    assert totals(bare, capsys, "--since", since) == 4
    other = bare.path.parent / "other.jsonl"
    run_report.append(other, replace(GOOD, at=now.isoformat()))
    assert totals(bare, capsys, "--log", str(other)) == 1
