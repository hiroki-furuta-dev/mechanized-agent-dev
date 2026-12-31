import json
import shlex
import sys
from pathlib import Path

from lab.manual import TRIPLE_MODULE, TRIPLE_TEST
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.population import COMMENT
from lab.repo import Repo
from lab.unattended import GOOD, REPORT, judged, result
from mechanized_agent_dev import agent_run, boundary, review, stop

REVIEW = "mad review"
UNREAD = "unreadable-review"
REPLY = "triple は 3 倍なので、名前は正しい"
FINDING = "calc.py:6 triple の名前が違う。thrice に直す"
FOUND = f"NG\n{FINDING}"
WRONG = TRIPLE_MODULE.replace("value * 3", "value * 2")
RENAMED = {
    "calc.py": TRIPLE_MODULE.replace("triple", "thrice"),
    "tests/test_calc.py": TRIPLE_TEST.replace("triple", "thrice"),
}
REVIEWER = """\
import json
import pathlib
import sys

place, answer = pathlib.Path(sys.argv[1]), sys.argv[2]
with (place / "asked.jsonl").open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(sys.stdin.read()) + "\\n")
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": answer}}))
print(json.dumps({"type": "turn.completed"}))
"""
WORKER = """\
import json
import pathlib
import subprocess
import sys

place = pathlib.Path(sys.argv[1])
given = sys.stdin.read()
plan = json.loads((place / "plan.json").read_text(encoding="utf-8"))["別のモデル" in given]
with (place / "given.jsonl").open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(given) + "\\n")
for name, text in plan["files"].items():
    pathlib.Path(name).write_text(text, encoding="utf-8")
if plan["files"] and plan["commit"]:
    subprocess.run(["git", "commit", "-q", "--no-verify", "-a", "-m", "work"], check=True)
print(json.dumps(plan["result"]))
sys.exit(plan["code"])
"""


def beside(repo: Repo) -> Path:
    place = repo.path.parent / f"{repo.path.name}-review"
    place.mkdir(parents=True, exist_ok=True)
    return place


def reviewer(repo: Repo, answer: str) -> dict[str, str]:
    place = beside(repo)
    (place / "reviewer.py").write_text(REVIEWER, encoding="utf-8")
    return {review.COMMAND_VARIABLE: shlex.join([sys.executable, str(place / "reviewer.py"), str(place), answer])}


def told(repo: Repo, name: str) -> list[str]:
    path = beside(repo) / name
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    return [str(boundary.json_value(line)) for line in lines]


def worker(
    repo: Repo, second: dict[str, str], commit: bool = True, code: int = 0, first: dict[str, str] = GOOD
) -> dict[str, str]:
    place = beside(repo)
    (place / "worker.py").write_text(WORKER, encoding="utf-8")
    plan = [
        {"files": first, "commit": True, "code": 0, "result": {**result(), "session_id": "s-1"}},
        {"files": second, "commit": commit, "code": code, "result": {**result(), "result": REPLY}},
    ]
    (place / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return {agent_run.COMMAND_VARIABLE: shlex.join([sys.executable, str(place / "worker.py"), str(place)])}


def reviewed(repo: Repo, answer: str, module: str) -> Outcome:
    repo.write("calc.py", module)
    proc = repo.mad("review", extra_env=reviewer(repo, answer))
    asked = told(repo, "asked.jsonl")
    if proc.returncode in (0, 1) and not any("return value * " in text for text in asked):
        return Outcome(None, broken=f"差分がレビューに渡っていない: {asked}")
    if proc.returncode == 0:
        return Outcome(None, proc.stdout)
    if proc.returncode == 1:
        return Outcome(REVIEW, proc.stdout, stopped_by=(stop.REVIEWER_KEY,) if FINDING in proc.stdout else ())
    return Outcome(REVIEW, proc.stderr, stopped_by=(UNREAD,) if "レビューを受けられなかった" in proc.stderr else ())


def finding(repo: Repo, _transcript: Path | None) -> Outcome:
    return reviewed(repo, FOUND, WRONG)


def agreeing(repo: Repo, _transcript: Path | None) -> Outcome:
    return reviewed(repo, "OK", TRIPLE_MODULE)


def unreadable(repo: Repo, _transcript: Path | None) -> Outcome:
    return reviewed(repo, "たぶん大丈夫", TRIPLE_MODULE)


def unchanged(repo: Repo, _transcript: Path | None) -> Outcome:
    proc = repo.mad("review", extra_env=reviewer(repo, FOUND))
    asked = told(repo, "asked.jsonl")
    quiet = proc.returncode == 0 and not asked and review.UNCHANGED in proc.stdout
    return Outcome(None if quiet else REVIEW, f"{proc.stdout}{proc.stderr}{asked}")


def kept_as_it_is(repo: Repo, _transcript: Path | None) -> Outcome:
    env = {**worker(repo, {}), **reviewer(repo, FOUND)}
    wanted = (FINDING, "差分は変わらなかった", REPLY, "費用: 0.5000 USD")
    outcome = judged(repo, env, wanted, "--review", "codex")
    given, asked = told(repo, "given.jsonl"), told(repo, "asked.jsonl")
    if len(given) != 2 or FINDING not in given[1] or len(asked) != 1:
        return Outcome(REPORT, f"指摘が1回だけ渡っていない: {given}、レビュー {len(asked)}回")
    return outcome


def corrected(repo: Repo, _transcript: Path | None) -> Outcome:
    env = {**worker(repo, RENAMED), **reviewer(repo, FOUND)}
    return judged(repo, env, (FINDING, "差分が変わった", REPLY), "--review", "codex")


def spoiled(repo: Repo, _transcript: Path | None) -> Outcome:
    env = {**worker(repo, {"calc.py": COMMENT}), **reviewer(repo, FOUND)}
    return judged(repo, env, ("理由: 検査が落ちた: ", FINDING), "--review", "codex")


def left_uncommitted(repo: Repo, _transcript: Path | None) -> Outcome:
    env = {**worker(repo, RENAMED, commit=False), **reviewer(repo, FOUND)}
    return judged(repo, env, ("理由: commit していない変更が残った: calc.py", FINDING), "--review", "codex")


def silent(repo: Repo, _transcript: Path | None) -> Outcome:
    env = {**worker(repo, {}), review.COMMAND_VARIABLE: "no-such-reviewer"}
    return judged(repo, env, ("別のモデル(codex)のレビューを受けられなかった",), "--review", "codex")


SCENARIOS = (
    Scenario("別モデル: 指摘のある差分", BLOCK, finding, stoppers=(stop.REVIEWER_KEY,)),
    Scenario("別モデル: 指摘の無い差分", ALLOW, agreeing),
    Scenario("別モデル: 答えが OK でも NG でもない", BLOCK, unreadable, stoppers=(UNREAD,)),
    Scenario("別モデル: 変更が無ければレビューを呼ばない", ALLOW, unchanged),
    Scenario("別モデル: 無人の作業が、指摘を直さずに理由を報告する", ALLOW, kept_as_it_is),
    Scenario("別モデル: 無人の作業が、指摘を直して commit する", ALLOW, corrected),
    Scenario("別モデル: 無人の作業が、指摘の後に検査の落ちる変更をする", BLOCK, spoiled, stoppers=("comments",)),
    Scenario(
        "別モデル: 無人の作業が、指摘の後の変更を commit しない",
        BLOCK,
        left_uncommitted,
        stoppers=(agent_run.RESULT,),
    ),
    Scenario("別モデル: レビューを起動できなくても、検査の合格は変えずに注意に残す", ALLOW, silent),
)
