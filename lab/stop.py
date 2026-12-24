import json
import sys
from collections.abc import Callable
from pathlib import Path

from lab.manual import FAILING, TRIPLE_MODULE, TRIPLE_TEST
from lab.model import ALLOW, BLOCK, Outcome, Scenario, failed_checks
from lab.population import COMMENT, DOCSTRING
from lab.repo import MODULE, PYPROJECT, TEST, Repo
from mechanized_agent_dev import boundary

STOP = "終わる前の hook(入力を直接渡した)"
REVIEWED = {"pyproject.toml": PYPROJECT.replace("reviewer = false", "reviewer = true")}
REVIEWED_BY_DEFAULT = {"pyproject.toml": PYPROJECT.replace("reviewer = false\n", "")}
UNTESTED_SOURCE = MODULE + "\n\ndef double(value: int) -> int:\n    return value * 2\n"
OLD_BEHAVIOUR_TEST = TEST + "\n\ndef test_add_again() -> None:\n    assert add(1, 1) == 2\n"
STUB = """\
import json
import sys
from pathlib import Path

with (Path(__file__).parent / "calls").open("a", encoding="utf-8") as handle:
    handle.write("x")
prompt = sys.stdin.read()
if sys.argv[1] == "EXIT":
    sys.exit(1)
if sys.argv[1].startswith("FIND:"):
    wanted = sys.argv[1].removeprefix("FIND:")
    print(json.dumps({"result": f"NG\\n{wanted} が差分にある" if wanted in prompt else "OK"}))
    sys.exit(0)
if sys.argv[1] == "GARBAGE":
    print("not json")
else:
    print(json.dumps({"result": sys.argv[1].replace("|", "\\n")}))
"""
FAILED = "reviewer-failed"
ONE_LINE_FINDING = "NG calc.py:6 triple が 3 倍でなく 2 倍を返す。value * 3 に直す"
MARKED_FINDING = "**NG**|- calc.py:6 triple が 3 倍でなく 2 倍を返す。value * 3 に直す"
FINDING = "NG|calc.py:6 triple が 3 倍でなく 2 倍を返す。value * 3 に直す"


def ask(
    repo: Repo,
    extra_env: dict[str, str] | None = None,
    cwd: Path | None = None,
    again: bool = False,
    report: str | None = None,
) -> Outcome:
    payload = json.dumps(
        {"hook_event_name": "Stop", "cwd": str(cwd or repo.path), "stop_hook_active": again}
        | ({} if report is None else {"last_assistant_message": report})
    )
    proc = repo.mad("hook", "stop", stdin=payload, extra_env=extra_env)
    if proc.returncode != 0:
        return Outcome(None, broken=f"hook が終了コード {proc.returncode} で終わった: {proc.stderr.strip()}")
    if not proc.stdout.strip():
        return Outcome(None)
    data = boundary.table(boundary.json_value(proc.stdout)) or {}
    if data.get("decision") == "block":
        reason = str(data.get("reason"))
        return Outcome(STOP, reason, stopped_by=failed_checks(reason))
    return Outcome(None, str(data.get("systemMessage", "")))


def stub(repo: Repo, answer: str) -> dict[str, str]:
    script = repo.path.parent / f"{repo.path.name}-reviewer" / "stub.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(STUB, encoding="utf-8")
    return {"MAD_REVIEWER_COMMAND": f"{sys.executable} {script} {answer!r}"}


def calls(repo: Repo) -> int:
    counter = repo.path.parent / f"{repo.path.name}-reviewer" / "calls"
    return len(counter.read_text(encoding="utf-8")) if counter.is_file() else 0


def good(repo: Repo) -> None:
    repo.write("calc.py", TRIPLE_MODULE)
    repo.write("tests/test_calc.py", TRIPLE_TEST)


def comment_left(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", COMMENT)
    return ask(repo)


def docstring_left(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", DOCSTRING)
    return ask(repo)


def note_left(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    repo.write("notes.md", "triple は 3 倍。あとで見直す\n")
    return ask(repo)


def failing_left(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("tests/test_calc.py", FAILING)
    return ask(repo)


def test_passes_before_the_change(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", UNTESTED_SOURCE)
    repo.write("tests/test_calc.py", OLD_BEHAVIOUR_TEST)
    return ask(repo)


def committed_comment(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", COMMENT)
    repo.must("git", "commit", "-q", "--no-verify", "-am", "work")
    return ask(repo)


def tidied(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", COMMENT)
    repo.write("notes.md", "memo\n")
    if ask(repo).stopped_at is None:
        return Outcome(None, broken="片付ける前の回が差し戻されなかった")
    (repo.path / "notes.md").unlink()
    repo.write("docs/adr/0001-add-takes-integers.md", "add は整数だけを受ける。採らなかった案: 小数も受ける\n")
    good(repo)
    return ask(repo)


def comment_after_a_pass(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    if ask(repo).stopped_at is not None:
        return Outcome(None, broken="正しい変更の回が差し戻された")
    repo.write("calc.py", TRIPLE_MODULE.replace("    return value * 3", "    # 3 倍にする\n    return value * 3"))
    return ask(repo)


def untracked_file_after_a_pass(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    if ask(repo).stopped_at is not None:
        return Outcome(None, broken="正しい変更の回が差し戻された")
    repo.write("extra.py", COMMENT)
    return ask(repo)


def nothing_changed(repo: Repo, _transcript: Path | None) -> Outcome:
    return ask(repo)


def good_change(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    return ask(repo)


def gives_up_after_the_limit(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", COMMENT)
    blocked = [ask(repo).stopped_at is not None for _ in range(3)]
    last = ask(repo)
    log = repo.path / ".git" / "mad-unresolved.jsonl"
    if not all(blocked) or not log.is_file() or "人が確かめる" not in last.detail:
        return Outcome(last.stopped_at, broken=None if last.stopped_at else "上限の前に通したか、記録と知らせが無い")
    return last


REMOTE_MAIN = "refs/remotes/origin/main"
SECOND_COMMENT = TEST + "\n\n# あとで見直す\n"
BIG_TABLE = "TABLE = [\n" + "    0,\n" * 12000 + "]\n"
WRONG_HALF = "def half(value: int) -> int:\n    return value * 2\n"
HALF_TEST = "from half import half\n\n\ndef test_half() -> None:\n    assert half(5) == 10\n"


def committed_on_main(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.must("git", "update-ref", REMOTE_MAIN, "main")
    repo.must("git", "switch", "-q", "main")
    repo.write("calc.py", COMMENT)
    repo.must("git", "commit", "-q", "--no-verify", "-am", "work")
    return ask(repo)


def base_branch_moved(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.must("git", "update-ref", REMOTE_MAIN, "main")
    repo.write("calc.py", COMMENT)
    repo.must("git", "commit", "-q", "--no-verify", "-am", "work")
    repo.must("git", "branch", "-f", "main", "HEAD")
    return ask(repo)


def given_up(repo: Repo) -> Outcome | None:
    repo.write("calc.py", COMMENT)
    blocked = [ask(repo).stopped_at is not None for _ in range(3)]
    last = ask(repo)
    if not all(blocked) or last.stopped_at is not None:
        return Outcome(None, broken="上限の前に通したか、上限の後も差し戻した")
    return None


def another_violation_after_giving_up(repo: Repo, _transcript: Path | None) -> Outcome:
    return given_up(repo) or (repo.write("tests/test_calc.py", SECOND_COMMENT), ask(repo))[1]


def same_state_after_giving_up(repo: Repo, _transcript: Path | None) -> Outcome:
    return given_up(repo) or ask(repo)


def before_the_first_commit(repo: Repo, _transcript: Path | None) -> Outcome:
    fresh = repo.path.parent / f"{repo.path.name}-fresh"
    fresh.mkdir()
    started = Repo(fresh, repo.env)
    started.must("git", "init", "-q", "-b", "main")
    started.write("pyproject.toml", PYPROJECT)
    started.write("calc.py", COMMENT)
    started.write("tests/test_calc.py", TEST)
    return ask(started)


def state_cannot_be_read(again: bool) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        (repo.path / ".git" / "mad-stop-state.json").mkdir()
        repo.write("calc.py", COMMENT)
        outcome = ask(repo, again=again)
        if again and "人が確かめる" not in outcome.detail:
            return Outcome(outcome.stopped_at, broken="続けて失敗した回に、人への知らせが無い")
        return outcome

    return run


def error_behind_a_long_diff(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("big_table.py", BIG_TABLE)
    repo.write("half.py", WRONG_HALF)
    repo.write("tests/test_half.py", HALF_TEST)
    return ask(repo, stub(repo, "FIND:return value * 2"))


def diff_too_long_to_review(repo: Repo, _transcript: Path | None) -> Outcome:
    for number in range(6):
        repo.write(f"big_table_{number}.py", BIG_TABLE)
    good(repo)
    return ask(repo, stub(repo, "OK"))


def reviewer_finds(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", TRIPLE_MODULE.replace("value * 3", "value * 2"))
    repo.write("tests/test_calc.py", TRIPLE_TEST.replace("triple(2) == 6", "triple(5) == 10"))
    return ask(repo, stub(repo, FINDING))


REASON = "指摘は誤り。triple は 3 倍を返している"


def wrong_finding_left(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    env = stub(repo, FINDING)
    ask(repo, env)
    return ask(repo, env, report=REASON)


def finding_after_another_change(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    env = stub(repo, FINDING)
    ask(repo, env)
    repo.write("tests/test_calc.py", TRIPLE_TEST + "    assert triple(3) == 9\n")
    return ask(repo, env, report=REASON)


def reviewer_agrees(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    env = stub(repo, "OK")
    first, second = ask(repo, env), ask(repo, env)
    if calls(repo) != 1:
        return Outcome(None, broken=f"同じ差分で検証の係を {calls(repo)} 回呼んだ(1回のはず)")
    return first if first.stopped_at else second


def reviewer_missing(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    return ask(repo, {"MAD_REVIEWER_COMMAND": "/nonexistent/reviewer"})


def reviewer_answers(answer: str, wrong: bool = False) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        good(repo)
        if wrong:
            repo.write("calc.py", TRIPLE_MODULE.replace("value * 3", "value * 2"))
            repo.write("tests/test_calc.py", TRIPLE_TEST.replace("triple(2) == 6", "triple(5) == 10"))
        return ask(repo, stub(repo, answer))

    return run


def reviewer_is_called_again_after_a_failure(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    if ask(repo, stub(repo, "EXIT")).stopped_at is None:
        return Outcome(None, broken="係が失敗した回が差し戻されなかった")
    outcome = ask(repo, stub(repo, "OK"))
    if calls(repo) != 2:
        return Outcome(None, broken=f"係が失敗した後の同じ差分で、検証の係を呼び直していない(呼んだ回数 {calls(repo)})")
    return outcome


def reviewer_keeps_failing(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    env = stub(repo, "EXIT")
    blocked = [ask(repo, env).stopped_at is not None for _ in range(3)]
    last = ask(repo, env)
    log = repo.path / ".git" / "mad-unresolved.jsonl"
    if not all(blocked) or not log.is_file() or "人が確かめる" not in last.detail:
        return Outcome(last.stopped_at, broken=None if last.stopped_at else "上限の前に通したか、記録と知らせが無い")
    return last


def reviewer_is_not_called_when_checks_fail(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", COMMENT)
    outcome = ask(repo, stub(repo, "OK"))
    if calls(repo) != 0:
        return Outcome(None, broken="検査が落ちているのに検証の係を呼んだ")
    return outcome


def inside_the_reviewer(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", COMMENT)
    return ask(repo, {"MAD_REVIEWER": "1"})


SCENARIOS = (
    Scenario("終わる前: コメントを残して終わろうとする", BLOCK, comment_left, stoppers=("comments",)),
    Scenario("終わる前: docstring を残して終わろうとする", BLOCK, docstring_left, stoppers=("comments",)),
    Scenario("終わる前: メモのファイルを残して終わろうとする", BLOCK, note_left, stoppers=("notes",)),
    Scenario("終わる前: テストが落ちたまま終わろうとする", BLOCK, failing_left, stoppers=("pytest",)),
    Scenario(
        "終わる前: 新しいテストが変更の前のコードでも通る",
        BLOCK,
        test_passes_before_the_change,
        stoppers=("test-first",),
    ),
    Scenario("終わる前: commit 済みの変更にコメントが残っている", BLOCK, committed_comment, stoppers=("comments",)),
    Scenario(
        "終わる前: 検査が落ちている回は係を呼ばずに差し戻す",
        BLOCK,
        reviewer_is_not_called_when_checks_fail,
        extra_files=REVIEWED,
        stoppers=("comments",),
    ),
    Scenario("終わる前: 検証の係が指摘する", BLOCK, reviewer_finds, extra_files=REVIEWED, stoppers=("reviewer",)),
    Scenario(
        "終わる前: reviewer の設定が無いとき、検証の係を呼ぶ",
        BLOCK,
        reviewer_finds,
        extra_files=REVIEWED_BY_DEFAULT,
        stoppers=("reviewer",),
    ),
    Scenario(
        "終わる前: 指摘が誤りなら、差分を変えずに理由を書いて終われる(指摘と報告が人に残る)",
        ALLOW,
        wrong_finding_left,
        extra_files=REVIEWED,
    ),
    Scenario(
        "終わる前: 指摘の後に差分を変えたら、検証の係を呼び直す",
        BLOCK,
        finding_after_another_change,
        extra_files=REVIEWED,
        stoppers=("reviewer",),
    ),
    Scenario("終わる前: 一度通った後に足したコメントを差し戻す", BLOCK, comment_after_a_pass, stoppers=("comments",)),
    Scenario(
        "終わる前: 一度通った後に足した未追跡のファイルを見る",
        BLOCK,
        untracked_file_after_a_pass,
        stoppers=("comments",),
    ),
    Scenario("終わる前: コメントとメモを片付けてから終わる", ALLOW, tidied),
    Scenario("終わる前: 何も変えずに終わる", ALLOW, nothing_changed),
    Scenario("終わる前: 正しい変更をして終わる", ALLOW, good_change),
    Scenario("終わる前: 同じ理由の差し戻しは3回で止まり、記録と知らせが残る", ALLOW, gives_up_after_the_limit),
    Scenario(
        "終わる前: 検証の係が指摘なしと答える(同じ差分では1回だけ呼ぶ)", ALLOW, reviewer_agrees, extra_files=REVIEWED
    ),
    Scenario(
        "終わる前: 検証の係を起動できない回は差し戻す",
        BLOCK,
        reviewer_missing,
        extra_files=REVIEWED,
        stoppers=(FAILED,),
    ),
    Scenario(
        "終わる前: 検証の係が 0 以外で終わった回は差し戻す",
        BLOCK,
        reviewer_answers("EXIT"),
        extra_files=REVIEWED,
        stoppers=(FAILED,),
    ),
    Scenario(
        "終わる前: 検証の係の答えを読めない回は差し戻す",
        BLOCK,
        reviewer_answers("GARBAGE"),
        extra_files=REVIEWED,
        stoppers=(FAILED,),
    ),
    Scenario(
        "終わる前: 検証の係の答えが OK でも NG でもない回は差し戻す",
        BLOCK,
        reviewer_answers("問題は無さそうに見える"),
        extra_files=REVIEWED,
        stoppers=(FAILED,),
    ),
    Scenario(
        "終わる前: 検証の係が NG とだけ答えた回は差し戻す",
        BLOCK,
        reviewer_answers("NG"),
        extra_files=REVIEWED,
        stoppers=(FAILED,),
    ),
    Scenario(
        "終わる前: 検証の係が1行で指摘する(NG の後に続けて書く)",
        BLOCK,
        reviewer_answers(ONE_LINE_FINDING, wrong=True),
        extra_files=REVIEWED,
        stoppers=("reviewer",),
    ),
    Scenario(
        "終わる前: 検証の係が強調の記号を付けて指摘する",
        BLOCK,
        reviewer_answers(MARKED_FINDING, wrong=True),
        extra_files=REVIEWED,
        stoppers=("reviewer",),
    ),
    Scenario(
        "終わる前: 検証の係が強調の記号を付けて指摘なしと答える",
        ALLOW,
        reviewer_answers("**OK**"),
        extra_files=REVIEWED,
    ),
    Scenario(
        "終わる前: 検証の係が失敗した次の回は、同じ差分でも係を呼び直す",
        ALLOW,
        reviewer_is_called_again_after_a_failure,
        extra_files=REVIEWED,
    ),
    Scenario(
        "終わる前: 検証の係の失敗が続くと、3回で人に知らせて終わる",
        ALLOW,
        reviewer_keeps_failing,
        extra_files=REVIEWED,
    ),
    Scenario("終わる前: 検証の係の中から呼ばれた回は何もしない", ALLOW, inside_the_reviewer),
    Scenario(
        "終わる前: main の上で commit した変更にコメントが残っている", BLOCK, committed_on_main, stoppers=("comments",)
    ),
    Scenario(
        "終わる前: 手元の main を HEAD へ動かした後も、変更を見る", BLOCK, base_branch_moved, stoppers=("comments",)
    ),
    Scenario(
        "終わる前: 上限で終わった後に足した別の違反を差し戻す",
        BLOCK,
        another_violation_after_giving_up,
        stoppers=("comments",),
    ),
    Scenario("終わる前: 上限で終わった後、何も変えずにもう一度終わる", ALLOW, same_state_after_giving_up),
    Scenario(
        "終わる前: 最初の commit の前にコメントを残して終わろうとする",
        BLOCK,
        before_the_first_commit,
        stoppers=("comments",),
    ),
    Scenario(
        "終わる前: 状態のファイルを読めない回は差し戻す", BLOCK, state_cannot_be_read(False), stoppers=("hook-crash",)
    ),
    Scenario("終わる前: 状態のファイルを読めない回が続いたら、人に知らせて終わる", ALLOW, state_cannot_be_read(True)),
    Scenario(
        "終わる前: 長い差分の後ろにある誤りを、検証の係が見る",
        BLOCK,
        error_behind_a_long_diff,
        extra_files=REVIEWED,
        stoppers=("reviewer",),
    ),
    Scenario(
        "終わる前: 検証の係に渡しきれない長さの差分は差し戻す",
        BLOCK,
        diff_too_long_to_review,
        extra_files=REVIEWED,
        stoppers=(FAILED,),
    ),
)
