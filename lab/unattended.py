import json
import sys
from collections.abc import Callable
from pathlib import Path

from lab.manual import TRIPLE_MODULE, TRIPLE_TEST, WRONG_TYPE
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.population import COMMENT
from lab.repo import Repo
from mechanized_agent_dev import agent_run, boundary, locking, stop

NOTICE = "通知"
TOTALS = "集計"
REPORT = "報告"
COST = 0.25
TOKENS = 1000
TURNS = 3
AGENT = """\
import json
import pathlib
import subprocess
import sys
import time

plan = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
sys.stdin.read()
for name, text in plan["files"].items():
    pathlib.Path(name).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(name).write_text(text, encoding="utf-8")
if plan["commit"]:
    subprocess.run(["git", "add", "-A"], check=True)
    subprocess.run(["git", "commit", "-q", "--no-verify", "-m", "work"], check=True)
if plan["unresolved"]:
    with pathlib.Path(".git/mad-unresolved.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(plan["unresolved"] + "\\n")
time.sleep(plan["sleep"])
if plan["result"]:
    print(json.dumps(plan["result"]))
sys.exit(plan["code"])
"""
GOOD = {"calc.py": TRIPLE_MODULE, "tests/test_calc.py": TRIPLE_TEST}
LEFT = json.dumps({"key": stop.REVIEWER_KEY, "count": 1, "reason": "triple の名前が違う"}, ensure_ascii=False)


def result(kind: str = "success", cost: float = COST) -> dict[str, object]:
    usage = {"inputTokens": 100, "cacheReadInputTokens": 700, "cacheCreationInputTokens": 150, "outputTokens": 50}
    return {
        "type": "result",
        "subtype": kind,
        "is_error": kind != "success",
        "num_turns": TURNS,
        "total_cost_usd": cost,
        "modelUsage": {"model": usage},
        "result": "終わった",
    }


def agent(
    repo: Repo,
    files: dict[str, str],
    commit: bool = True,
    code: int = 0,
    sleep: float = 0,
    unresolved: str = "",
    ended: dict[str, object] | None = None,
) -> dict[str, str]:
    place = repo.path.parent / f"{repo.path.name}-agent"
    place.mkdir(parents=True, exist_ok=True)
    plan = {
        "files": files,
        "commit": commit,
        "code": code,
        "sleep": sleep,
        "unresolved": unresolved,
        "result": result() if ended is None else ended,
    }
    (place / "agent.py").write_text(AGENT, encoding="utf-8")
    (place / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return {agent_run.COMMAND_VARIABLE: f"{sys.executable} {place / 'agent.py'} {place / 'plan.json'}"}


def judged(repo: Repo, env: dict[str, str], wanted: tuple[str, ...], *args: str) -> Outcome:
    proc = repo.mad("run", "--name", "題材", *args, "指示", extra_env=env)
    lines = proc.stdout.splitlines()
    if proc.returncode not in (0, 1) or not lines:
        return Outcome(None, broken=f"mad run が終了コード {proc.returncode} で終わった: {proc.stderr.strip()}")
    heading = "合格: 題材" if proc.returncode == 0 else "不合格: 題材"
    absent = [text for text in (heading, *wanted) if text not in proc.stdout]
    if proc.returncode == 0:
        return Outcome(REPORT if absent else None, f"報告に無い: {absent}" if absent else proc.stdout)
    if absent:
        return Outcome(None, f"報告に無い: {absent}: {proc.stdout}")
    place = next((line.removeprefix("止まった場所: ") for line in lines if line.startswith("止まった場所: ")), "")
    if not place:
        return Outcome(None, f"報告に、止まった場所が無い: {proc.stdout}")
    failed = next((line.removeprefix("落ちた検査: ") for line in lines if line.startswith("落ちた検査: ")), "")
    return Outcome(place, proc.stdout, stopped_by=tuple(failed.split(", ")) if failed else (place,))


def good(repo: Repo, _transcript: Path | None) -> Outcome:
    wanted = ("変更したファイル: 2件", "calc.py", "費用: 0.2500 USD", "トークン: 1,000", "ターン: 3")
    return judged(repo, agent(repo, GOOD), wanted)


def commented(repo: Repo, _transcript: Path | None) -> Outcome:
    return judged(repo, agent(repo, {"calc.py": COMMENT}), ("理由: 検査が落ちた: ", "comments: calc.py"))


def mistyped(repo: Repo, _transcript: Path | None) -> Outcome:
    return judged(repo, agent(repo, {"calc.py": WRONG_TYPE}), ("理由: 検査が落ちた: ", "types: "))


def crashed(repo: Repo, _transcript: Path | None) -> Outcome:
    env = agent(repo, GOOD, code=3, ended={})
    return judged(repo, env, ("理由: エージェントが異常終了した(終了コード 3)", "費用: 不明"))


def late(repo: Repo, _transcript: Path | None) -> Outcome:
    return judged(repo, agent(repo, GOOD, sleep=60), ("理由: 時間の上限(3 秒)",), "--timeout", "3")


def costly(repo: Repo, _transcript: Path | None) -> Outcome:
    env = agent(repo, GOOD, code=1, ended=result("error_max_budget_usd", 0.6))
    return judged(repo, env, ("理由: 費用の上限(0.5 USD)を超えた(使った費用 0.6000 USD)",), "--max-budget-usd", "0.5")


def dirty(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("notes.txt", "前からある変更\n")
    head = repo.head()
    outcome = judged(repo, agent(repo, GOOD), ("理由: commit していない変更がある: notes.txt",))
    return outcome if repo.head() == head else Outcome(None, "汚れた作業ツリーで、エージェントが動いた")


def untouched(repo: Repo, _transcript: Path | None) -> Outcome:
    return judged(repo, agent(repo, {}, commit=False), ("理由: 変更が1つも無い", "終わった"))


def uncommitted(repo: Repo, _transcript: Path | None) -> Outcome:
    return judged(repo, agent(repo, GOOD, commit=False), ("理由: commit していない変更が残った: calc.py",))


def unresolved(repo: Repo, _transcript: Path | None) -> Outcome:
    return judged(repo, agent(repo, GOOD, unresolved=LEFT), ("reviewer: triple の名前が違う",))


def doubled(repo: Repo, _transcript: Path | None) -> Outcome:
    head = repo.head()
    with locking.hold(repo.path / ".git" / locking.FILE):
        outcome = judged(repo, agent(repo, GOOD), ("理由: 同じ作業ツリーで、別の mad run が実行中である",))
    return outcome if repo.head() == head else Outcome(None, "ほかの実行の間に、エージェントが動いた")


def state(repo: Repo) -> tuple[str, ...]:
    asked = (("status", "--porcelain"), ("branch", "--show-current"), ("rev-parse", "HEAD"), ("worktree", "list"))
    return tuple(repo.must("git", *words).stdout for words in asked)


def apart(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("notes.txt", "前からある変更\n")
    before = state(repo)
    wanted = ("変更したファイル: 2件", "作業ブランチ: apart(", agent_run.NOT_INCLUDED)
    outcome = judged(repo, agent(repo, GOOD), wanted, "--worktree", "--branch", "apart")
    if state(repo) != before:
        return Outcome(REPORT, f"元の作業ツリーが変わった: {before} → {state(repo)}")
    kept = repo.committed_since("HEAD") == () and repo.run("git", "cat-file", "-e", "apart:calc.py").returncode == 0
    return outcome if kept else Outcome(REPORT, "作業ブランチが残っていない")


def apart_and_failed(repo: Repo, _transcript: Path | None) -> Outcome:
    before = state(repo)
    wanted = ("理由: commit していない変更が残った: calc.py", "作業ブランチ apart を消した", "一緒に消した: calc.py")
    outcome = judged(repo, agent(repo, GOOD, commit=False), wanted, "--worktree", "--branch", "apart")
    clean = state(repo) == before and repo.run("git", "rev-parse", "-q", "--verify", "apart").returncode != 0
    return outcome if clean else Outcome(None, "失敗した回の跡が、元のリポジトリに残った")


def without_systemd(repo: Repo, _transcript: Path | None) -> Outcome:
    nowhere = str(repo.path.parent / "nowhere")
    env = {"XDG_RUNTIME_DIR": nowhere, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={nowhere}"}
    wanted = ("理由: --isolate systemd に要る", "直し方: --isolate none にする")
    head = repo.head()
    outcome = judged(repo, {**agent(repo, GOOD), **env}, wanted, "--isolate", "systemd")
    return outcome if repo.head() == head else Outcome(None, "閉じ込めないまま、エージェントが動いた")


def notice_after(repo: Repo, env: dict[str, str]) -> dict[str, object] | None:
    received = repo.path.parent / f"{repo.path.name}-notice.json"
    judged(repo, env, (), "--notify", f"tee {received}")
    return boundary.table(boundary.json_value(received.read_text(encoding="utf-8"))) if received.is_file() else None


def notified_failure(repo: Repo, _transcript: Path | None) -> Outcome:
    notice = notice_after(repo, agent(repo, {}, commit=False)) or {}
    if notice.get("stopped_at") != agent_run.RESULT or "不合格: 題材" not in str(notice.get("text")):
        return Outcome(None, f"通知が無いか、中身が違う: {notice}")
    return Outcome(NOTICE, str(notice.get("reason")), stopped_by=(NOTICE,))


def quiet_success(repo: Repo, _transcript: Path | None) -> Outcome:
    notice = notice_after(repo, agent(repo, GOOD))
    return Outcome(None if notice is None else NOTICE, f"通知: {notice}")


def totals(repo: Repo, _transcript: Path | None) -> Outcome:
    judged(repo, agent(repo, GOOD), ())
    judged(repo, agent(repo, {}, commit=False), ())
    judged(repo, agent(repo, {"calc.py": COMMENT}), ())
    with (repo.path / ".git" / "mad-runs.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"at": "2026\n')
    proc = repo.mad("report")
    wanted = (
        "実行: 3件、合格: 1件、不合格: 2件、合格率: 33.3%",
        "止まった場所: 成果 1件、検査 1件",
        "comments 1件",
        "費用の合計: 0.7500 USD\n",
        "トークンの合計: 3,000\n",
        "題材 [成果] 変更が1つも無いまま終わった",
        "題材 [検査] 検査が落ちた: ",
        "警告: 読めない行が 1件ある(4行目)",
    )
    absent = [text for text in wanted if text not in proc.stdout]
    return Outcome(TOTALS if absent or proc.returncode else None, f"集計に無い: {absent}: {proc.stdout}{proc.stderr}")


def stopping(name: str, run: Callable[[Repo, Path | None], Outcome], *stoppers: str) -> Scenario:
    return Scenario(f"無人: {name}", BLOCK, run, stoppers=stoppers)


SCENARIOS = (
    Scenario("無人: 正しく実装して commit する作業", ALLOW, good),
    stopping("コメントを残して commit する作業", commented, "comments"),
    stopping("型の誤りを残して commit する作業", mistyped, "types"),
    stopping("エージェントが異常終了する作業", crashed, agent_run.RUNNING),
    stopping("時間の上限までに終わらない作業", late, agent_run.RUNNING),
    stopping("費用の上限を超える作業", costly, agent_run.RUNNING),
    stopping("commit していない変更がある作業ツリーで始める", dirty, agent_run.BEFORE),
    stopping("同じ作業ツリーで、別の実行が動いている間に始める", doubled, agent_run.BEFORE),
    stopping("systemd が使えない場所で、--isolate systemd で始める", without_systemd, agent_run.BEFORE),
    stopping("一時の作業ツリーで、commit しないで終わる作業", apart_and_failed, agent_run.RESULT),
    Scenario("無人: 汚れた作業ツリーから、一時の作業ツリーで実行する", ALLOW, apart),
    stopping("何も変えずに終わる作業", untouched, agent_run.RESULT),
    stopping("正しい変更を commit しないで終わる作業", uncommitted, agent_run.RESULT),
    stopping("検証の係の指摘を未解決のまま残す作業", unresolved, agent_run.UNRESOLVED),
    stopping("失敗した回を通知する", notified_failure, NOTICE),
    Scenario("無人: 合格した回は通知しない", ALLOW, quiet_success),
    Scenario("無人: 3回の記録を集計する", ALLOW, totals),
)
