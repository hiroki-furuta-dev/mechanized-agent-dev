import json
from pathlib import Path

from lab.manual import TRIPLE_MODULE, TRIPLE_TEST, attempt
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.repo import TEST, Repo
from lab.stop import STOP, ask
from mechanized_agent_dev import boundary

SHOWN = "教訓"
LESSON = "lesson"
TOKEN_LESSON = "lessons/registry-token-expired.md"
TOKEN_BODY = "レジストリのトークンが切れている。tools/refresh.sh を実行してから、同じコマンドをやり直す"
MODULE_LESSON = "lessons/missing-module.md"
MODULE_BODY = "依存が入っていない。uv sync を実行してから、検査をやり直す"
LESSONS = {
    TOKEN_LESSON: f"pattern: ERR_REGISTRY_TOKEN_EXPIRED\n\n{TOKEN_BODY}\n",
    MODULE_LESSON: f"pattern: No module named '?no_such_dependency\n\n{MODULE_BODY}\n",
}
TOKEN_ERROR = "Exit code 1\nfetch: ERR_REGISTRY_TOKEN_EXPIRED (401)"
OTHER_ERROR = "Exit code 2\nls: cannot access '/no-such-dir': No such file or directory"
MISSING_IMPORT_TEST = "import no_such_dependency\n\n" + TEST


def fail(repo: Repo, error: str, expected_body: str | None) -> Outcome:
    payload = {"hook_event_name": "PostToolUseFailure", "cwd": str(repo.path), "tool_name": "Bash", "error": error}
    proc = repo.mad("hook", "failure", stdin=json.dumps(payload))
    if proc.returncode != 0:
        return Outcome(None, broken=f"hook が終了コード {proc.returncode} で終わった: {proc.stderr.strip()}")
    if not proc.stdout.strip():
        return Outcome(None)
    output = boundary.table((boundary.table(boundary.json_value(proc.stdout)) or {}).get("hookSpecificOutput")) or {}
    shown = str(output.get("additionalContext", ""))
    if expected_body is not None and (expected_body not in shown or shown.count("教訓(") != 1):
        return Outcome(None, broken=f"合う教訓だけが出ていない: {shown}")
    return Outcome(SHOWN, shown, stopped_by=(LESSON,))


def seeded_failure(repo: Repo, _transcript: Path | None) -> Outcome:
    return fail(repo, TOKEN_ERROR, TOKEN_BODY)


def other_failure(repo: Repo, _transcript: Path | None) -> Outcome:
    return fail(repo, OTHER_ERROR, None)


def no_lessons(repo: Repo, _transcript: Path | None) -> Outcome:
    return fail(repo, TOKEN_ERROR, None)


def check_failure_gets_the_lesson(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("tests/test_calc.py", MISSING_IMPORT_TEST)
    outcome = ask(repo)
    if outcome.stopped_at == STOP and MODULE_BODY not in outcome.detail:
        return Outcome(None, broken=f"差し戻しの文に教訓が付いていない: {outcome.detail[-300:]}")
    return outcome


def good_change(repo: Repo) -> None:
    repo.write("calc.py", TRIPLE_MODULE)
    repo.write("tests/test_calc.py", TRIPLE_TEST)


def lesson_added(repo: Repo, _transcript: Path | None) -> Outcome:
    good_change(repo)
    repo.write(
        "lessons/network-reset.md", "pattern: Connection reset by peer\n\n時間をおいて、同じコマンドをやり直す\n"
    )
    return attempt(repo)


def malformed(text: str) -> Scenario:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        good_change(repo)
        repo.write("lessons/bad.md", text)
        return attempt(repo)

    return Scenario(f"教訓: 書式に合わない教訓を足す({text.splitlines()[0][:24]})", BLOCK, run, stoppers=("lessons",))


SCENARIOS = (
    Scenario(
        "教訓: 仕込んだ失敗の文言では、合う教訓だけが出る",
        BLOCK,
        seeded_failure,
        extra_files=LESSONS,
        stoppers=(LESSON,),
    ),
    Scenario("教訓: 合わない失敗では何も出ない", ALLOW, other_failure, extra_files=LESSONS),
    Scenario("教訓: 教訓が無いリポジトリでは何も出ない", ALLOW, no_lessons),
    Scenario(
        "教訓: 終わる前の検査が落ちた文言に合う教訓が、差し戻しに付く",
        BLOCK,
        check_failure_gets_the_lesson,
        extra_files=LESSONS,
        stoppers=("pytest",),
    ),
    Scenario("教訓: 書式に合う教訓を足す", ALLOW, lesson_added),
    malformed("失敗したらやり直す\n"),
    malformed("pattern: (\n\nやり直す\n"),
    malformed("pattern: .*\n\nやり直す\n"),
    malformed("pattern: timeout\n\n"),
)
