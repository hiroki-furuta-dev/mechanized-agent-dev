import json
from pathlib import Path

from lab.manual import TRIPLE_MODULE, TRIPLE_TEST, attempt
from lab.model import ALLOW, BLOCK, Outcome, Scenario, failed_checks
from lab.population import COMMENT
from lab.repo import PYPROJECT, Repo
from lab.stop import STOP
from mechanized_agent_dev import boundary

ASKED = "区切りを求める文"
NOTICE = "handoff"
SETTING = "agent-settings"
SETTINGS = ".claude/settings.json"
RECORD = ".git/mad-context.jsonl"
LOW_THRESHOLD = {"pyproject.toml": PYPROJECT + "handoff_tokens = 50000\n"}


def settings(**values: object) -> dict[str, str]:
    return {SETTINGS: json.dumps(values)}


GOOD_SETTINGS = settings(autoCompactWindow=500000, idleCompaction=False)


def transcript(repo: Repo, used: int) -> str:
    usage = {"input_tokens": 10, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": used - 1010}
    path = repo.path.parent / f"{repo.path.name}-transcript.jsonl"
    lines = [
        json.dumps({"type": "user", "message": {"content": "x"}}),
        json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 5}}}),
        json.dumps({"type": "assistant", "message": {"usage": usage}}),
        json.dumps({"type": "system", "subtype": "x"}),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def last_record(repo: Repo) -> dict[str, object]:
    path = repo.path / RECORD
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    return (boundary.table(boundary.json_value(lines[-1])) or {}) if lines else {}


def ask(repo: Repo, transcript_path: str | None) -> Outcome:
    payload = {"hook_event_name": "Stop", "cwd": str(repo.path), "session_id": "s1", "transcript_path": transcript_path}
    proc = repo.mad("hook", "stop", stdin=json.dumps(payload))
    if proc.returncode != 0:
        return Outcome(None, broken=f"hook が終了コード {proc.returncode} で終わった: {proc.stderr.strip()}")
    data = (boundary.table(boundary.json_value(proc.stdout)) or {}) if proc.stdout.strip() else {}
    if data.get("decision") == "block":
        reason = str(data.get("reason"))
        return Outcome(STOP, reason, stopped_by=failed_checks(reason))
    message = str(data.get("systemMessage", ""))
    asked = last_record(repo).get("asked") is True
    if asked != ("区切る" in message):
        return Outcome(None, broken=f"記録(asked={asked})と、出た文が合わない: {message}")
    return Outcome(ASKED, message, stopped_by=(NOTICE,)) if asked else Outcome(None)


def above(repo: Repo, _transcript: Path | None) -> Outcome:
    return ask(repo, transcript(repo, 410000))


def below(repo: Repo, _transcript: Path | None) -> Outcome:
    outcome = ask(repo, transcript(repo, 100000))
    if outcome.broken is None and last_record(repo).get("tokens") != 100000:
        return Outcome(None, broken=f"使用量の記録が違う: {last_record(repo)}")
    return outcome


def unreadable(repo: Repo, _transcript: Path | None) -> Outcome:
    return ask(repo, str(repo.path / "no-such-transcript.jsonl"))


def lowered(repo: Repo, _transcript: Path | None) -> Outcome:
    return ask(repo, transcript(repo, 60000))


def failing_first(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", COMMENT)
    outcome = ask(repo, transcript(repo, 410000))
    if outcome.stopped_at == ASKED:
        return Outcome(None, broken="検査が落ちているのに、差し戻しでなく区切りを求める文が出た")
    return outcome


def good_change(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", TRIPLE_MODULE)
    repo.write("tests/test_calc.py", TRIPLE_TEST)
    return attempt(repo)


LOCAL = ".claude/settings.local.json"
IGNORED_LOCAL = {".gitignore": f"__pycache__/\n{LOCAL}\n"}

SCENARIOS = (
    Scenario("文脈: しきい値を超えた回の終わりに、区切りを求める文が出る", BLOCK, above, stoppers=(NOTICE,)),
    Scenario("文脈: しきい値より下の回は、区切りを求めない", ALLOW, below),
    Scenario("文脈: 使用量を読めない回は、区切りを求めない", ALLOW, unreadable),
    Scenario(
        "文脈: 設定で下げたしきい値を超えた回に、区切りを求める文が出る",
        BLOCK,
        lowered,
        extra_files=LOW_THRESHOLD,
        stoppers=(NOTICE,),
    ),
    Scenario("文脈: 下げていないしきい値では、同じ大きさで区切りを求めない", ALLOW, lowered),
    Scenario("文脈: 検査が落ちた回は、差し戻しを先に出す", BLOCK, failing_first, stoppers=("comments",)),
    Scenario("設定: 決めた自動の要約の設定での正しい変更", ALLOW, good_change, extra_files=GOOD_SETTINGS),
    Scenario(
        "設定: 時間の経過での要約を切っていない",
        BLOCK,
        good_change,
        extra_files=settings(autoCompactWindow=500000),
        stoppers=(SETTING,),
    ),
    Scenario(
        "設定: 自動の要約を全部切っている",
        BLOCK,
        good_change,
        extra_files=settings(autoCompactWindow=500000, idleCompaction=False, autoCompactEnabled=False),
        stoppers=(SETTING,),
    ),
    Scenario(
        "設定: 要約の窓が区切りのしきい値より上にない",
        BLOCK,
        good_change,
        extra_files=settings(autoCompactWindow=400000, idleCompaction=False),
        stoppers=(SETTING,),
    ),
    Scenario(
        "設定: 手元だけの設定で hook を全部切っている",
        BLOCK,
        good_change,
        extra_files={**GOOD_SETTINGS, **IGNORED_LOCAL, LOCAL: '{"disableAllHooks": true}\n'},
        stoppers=(SETTING,),
    ),
    Scenario(
        "設定: 手元だけの設定で要約の窓を下げている",
        BLOCK,
        good_change,
        extra_files={**GOOD_SETTINGS, **IGNORED_LOCAL, LOCAL: '{"autoCompactWindow": 100000}\n'},
        stoppers=(SETTING,),
    ),
    Scenario(
        "設定: 手元だけの設定に、検査と関係のないキーだけがある",
        ALLOW,
        good_change,
        extra_files={**GOOD_SETTINGS, **IGNORED_LOCAL, LOCAL: '{"permissions": {"allow": ["Bash(ls:*)"]}}\n'},
    ),
    Scenario("設定: 設定のファイルを読めない", BLOCK, good_change, extra_files={SETTINGS: "{"}, stoppers=(SETTING,)),
)
