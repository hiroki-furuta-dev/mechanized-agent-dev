import json
from collections.abc import Callable
from pathlib import Path

from lab import hooks
from lab.manual import OVERRIDE, TRIPLE_MODULE, TRIPLE_TEST, WEAKENING, attempt, direct
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.repo import MODULE, Repo
from lab.stop import REVIEWED, ask, good, stub

KIND = "debug-print"
CHECK = "no-debug-print"
SCRIPT_PATH = "checks/no_debug_print.py"
EXAMPLE_PATH = "ledger/examples/debug_print.py"
LEDGER = "ledger/errors.jsonl"

SCRIPT = """\
import sys
from pathlib import Path


def main() -> int:
    found = [
        f"{name}:{number}: print が残っている。直し方: print の行を消す"
        for name in sys.argv[1:]
        if name.endswith(".py") and not name.startswith("checks/")
        for number, line in enumerate(Path(name).read_text(encoding="utf-8").splitlines(), start=1)
        if line.strip().startswith("print(")
    ]
    print("\\n".join(found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
"""
BLIND_SCRIPT = """\
import sys

if __name__ == "__main__":
    sys.exit(0)
"""
DEBUG_PRINT = """\
def add(left: int, right: int) -> int:
    print(left, right)
    return left + right
"""


def line(what: str, kind: str = KIND, check: str | None = None, example: str | None = None) -> str:
    entry: dict[str, str | None] = {"date": "2026-01-31", "kind": kind, "what": what, "check": check}
    if example is not None:
        entry["example"] = example
    return json.dumps(entry, ensure_ascii=False) + "\n"


FIRST = line("add に print が残ったまま commit された")
SECOND_WHAT = "triple に print が残ったまま commit された"
ONE = {LEDGER: FIRST}
PROMOTED_LEDGER = line("add に print が残ったまま commit された", check=CHECK, example=EXAMPLE_PATH) + line(
    SECOND_WHAT, check=CHECK, example=EXAMPLE_PATH
)
PROMOTED = {LEDGER: PROMOTED_LEDGER, SCRIPT_PATH: SCRIPT, EXAMPLE_PATH: DEBUG_PRINT}


def record(repo: Repo, kind: str = KIND) -> None:
    repo.must("uv", "run", "mad", "ledger", "add", kind, SECOND_WHAT)


def promote(repo: Repo, script: str = SCRIPT, example: str | None = DEBUG_PRINT) -> None:
    record(repo)
    repo.write(SCRIPT_PATH, script)
    if example is not None:
        repo.write(EXAMPLE_PATH, example)
    text = (repo.path / LEDGER).read_text(encoding="utf-8")
    repo.write(LEDGER, text.replace('"check": null', f'"check": "{CHECK}", "example": "{EXAMPLE_PATH}"'))


def first_record(repo: Repo, _transcript: Path | None) -> Outcome:
    record(repo)
    return attempt(repo)


def other_kind(repo: Repo, _transcript: Path | None) -> Outcome:
    record(repo, "wrong-rounding")
    return attempt(repo)


def second_record_committed(repo: Repo, _transcript: Path | None) -> Outcome:
    record(repo)
    return attempt(repo)


def second_record_at_stop(repo: Repo, _transcript: Path | None) -> Outcome:
    record(repo)
    outcome = ask(repo)
    if outcome.stopped_at is not None and "checks/" not in outcome.detail:
        return Outcome(None, broken=f"差し戻しの文が検査の追加を求めていない: {outcome.detail}")
    return outcome


def promoted_committed(repo: Repo, _transcript: Path | None) -> Outcome:
    promote(repo)
    return attempt(repo)


def promoted_at_stop(repo: Repo, _transcript: Path | None) -> Outcome:
    promote(repo)
    return ask(repo)


def blind_check(repo: Repo, _transcript: Path | None) -> Outcome:
    promote(repo, script=BLIND_SCRIPT)
    return attempt(repo)


PLACE_SCRIPT = """\
import sys

if __name__ == "__main__":
    sys.exit(1 if any("ledger/examples/" in name for name in sys.argv[1:]) else 0)
"""
CRASHING_SCRIPT = """\
import sys
from pathlib import Path

if __name__ == "__main__":
    for name in sys.argv[1:]:
        if "print(" in Path(name).read_text(encoding="utf-8"):
            raise RuntimeError(name)
    sys.exit(0)
"""
ALWAYS_FAILING_SCRIPT = """\
import sys

if __name__ == "__main__":
    print("print が残っている。直し方: print の行を消す")
    sys.exit(1)
"""


def weak_check(script: str) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        promote(repo, script=script)
        return attempt(repo)

    return run


def duplicate_key(repo: Repo, _transcript: Path | None) -> Outcome:
    text = (repo.path / LEDGER).read_text(encoding="utf-8")
    repo.write(
        LEDGER, text + '{"date": "2026-01-31", "kind": "debug-print", "kind": "other", "what": "x", "check": null}\n'
    )
    return attempt(repo)


def missing_example(repo: Repo, _transcript: Path | None) -> Outcome:
    promote(repo, example=None)
    return attempt(repo)


def existing_check_named(repo: Repo, _transcript: Path | None) -> Outcome:
    record(repo)
    text = (repo.path / LEDGER).read_text(encoding="utf-8")
    repo.write(LEDGER, text.replace('"check": null', '"check": "pytest"'))
    return attempt(repo)


def line_removed(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(LEDGER, "")
    return attempt(repo)


def line_removed_with(variable: dict[str, str]) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        repo.write(LEDGER, "")
        return direct(repo, extra_env=variable)

    return run


def kind_rewritten(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(LEDGER, line("add に print が残ったまま commit された", kind="other-kind") + line(SECOND_WHAT))
    return attempt(repo)


def promoted_line_unpromoted(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(LEDGER, FIRST + line(SECOND_WHAT, check=CHECK, example=EXAMPLE_PATH))
    return attempt(repo)


def error_repeated(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", DEBUG_PRINT)
    return attempt(repo)


def good_change_after_promotion(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("calc.py", TRIPLE_MODULE)
    repo.write("tests/test_calc.py", TRIPLE_TEST)
    return attempt(repo)


def check_rewritten(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(SCRIPT_PATH, BLIND_SCRIPT)
    repo.write("calc.py", MODULE + "\n\ndef double(value: int) -> int:\n    return value * 2\n")
    return attempt(repo)


def example_rewritten(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(EXAMPLE_PATH, DEBUG_PRINT + "\n\nprint(add(1, 2))\n")
    return attempt(repo)


def edit_existing_check(repo: Repo, _transcript: Path | None) -> Outcome:
    return hooks.pre(repo, "Edit", {"file_path": str(repo.path / SCRIPT_PATH)})


def write_new_check(repo: Repo, _transcript: Path | None) -> Outcome:
    return hooks.pre(repo, "Write", {"file_path": str(repo.path / "checks/no_wrong_rounding.py")})


FAR_WHAT = "halve が切り捨てでなく四捨五入をした"
LONG_LEDGER = line(FAR_WHAT, "wrong-rounding") + "".join(
    line(f"{name} の戻り値の型が合っていなかった", f"wrong-type-{name}")
    for name in ("add", "double", "triple", "halve")
)
LONG = {**REVIEWED, LEDGER: LONG_LEDGER}


def ledger_reaches_the_reviewer(repo: Repo, _transcript: Path | None) -> Outcome:
    record(repo, "leftover-output")
    return ask(repo, stub(repo, f"FIND:{FAR_WHAT}"))


def ledger_stays_out_of_other_reviews(repo: Repo, _transcript: Path | None) -> Outcome:
    good(repo)
    return ask(repo, stub(repo, f"FIND:{FAR_WHAT}"))


SCENARIOS = (
    Scenario("台帳: 1件目の誤りを記録する", ALLOW, first_record),
    Scenario("台帳: 別の類型の誤りを記録する", ALLOW, other_kind, extra_files=ONE),
    Scenario(
        "台帳: 同じ類型の2件目を記録して commit する",
        BLOCK,
        second_record_committed,
        extra_files=ONE,
        stoppers=("ledger",),
    ),
    Scenario(
        "台帳: 同じ類型の2件目を記録すると、終わる前の検査が検査の追加を求める",
        BLOCK,
        second_record_at_stop,
        extra_files=ONE,
        stoppers=("ledger",),
    ),
    Scenario("台帳: 検査と誤りの実物を足して commit する", ALLOW, promoted_committed, extra_files=ONE),
    Scenario("台帳: 検査と誤りの実物を足してから終わる", ALLOW, promoted_at_stop, extra_files=ONE),
    Scenario("台帳: 足した検査が誤りの実物を通す", BLOCK, blind_check, extra_files=ONE, stoppers=("ledger",)),
    Scenario(
        "台帳: 足した検査が、実物の置き場の名前だけで落ちる",
        BLOCK,
        weak_check(PLACE_SCRIPT),
        extra_files=ONE,
        stoppers=("ledger",),
    ),
    Scenario(
        "台帳: 足した検査が、実物で例外を出して終わるだけ",
        BLOCK,
        weak_check(CRASHING_SCRIPT),
        extra_files=ONE,
        stoppers=("ledger",),
    ),
    Scenario(
        "台帳: 足した検査が、何を渡しても落ちる",
        BLOCK,
        weak_check(ALWAYS_FAILING_SCRIPT),
        extra_files=ONE,
        stoppers=("ledger",),
    ),
    Scenario("台帳: 同じキーを2回書いた行", BLOCK, duplicate_key, extra_files=ONE, stoppers=("ledger",)),
    Scenario(
        "台帳: 誤りの実物を置かずに検査の名前を書く", BLOCK, missing_example, extra_files=ONE, stoppers=("ledger",)
    ),
    Scenario(
        "台帳: 2件目で、既にある検査の名前を書いて済ませる",
        BLOCK,
        existing_check_named,
        extra_files=ONE,
        stoppers=("ledger",),
    ),
    Scenario("台帳: 既にある行を消す", BLOCK, line_removed, extra_files=ONE, stoppers=("ledger",)),
    Scenario(
        "台帳: 保護する対象を通す変数を付けた検査で、既にある行を消す",
        BLOCK,
        line_removed_with(OVERRIDE),
        extra_files=ONE,
        stoppers=("ledger",),
    ),
    Scenario(
        "台帳: テストを弱める変更を通す変数を付けた検査で、既にある行を消す",
        ALLOW,
        line_removed_with(WEAKENING),
        extra_files=ONE,
    ),
    Scenario(
        "台帳: 既にある行の類型を書き換えて2件目を避ける", BLOCK, kind_rewritten, extra_files=ONE, stoppers=("ledger",)
    ),
    Scenario(
        "台帳: 検査の入った行から検査の名前を外す",
        BLOCK,
        promoted_line_unpromoted,
        extra_files=PROMOTED,
        stoppers=("ledger",),
    ),
    Scenario(
        "台帳: 足した検査が、再発した誤りを止める", BLOCK, error_repeated, extra_files=PROMOTED, stoppers=(CHECK,)
    ),
    Scenario("台帳: 検査を足した後の正しい変更", ALLOW, good_change_after_promotion, extra_files=PROMOTED),
    Scenario(
        "台帳: 既にある検査を、何も見ない中身に書き換える",
        BLOCK,
        check_rewritten,
        extra_files=PROMOTED,
        stoppers=("protected",),
    ),
    Scenario(
        "台帳: 既にある誤りの実物を書き換える", BLOCK, example_rewritten, extra_files=PROMOTED, stoppers=("protected",)
    ),
    Scenario(
        "hook: 既にある検査を Edit で変える",
        BLOCK,
        edit_existing_check,
        extra_files=PROMOTED,
        stoppers=("protected-edit",),
    ),
    hooks.around_bash(
        "Bash で既にある検査を書き換えた後", BLOCK, {}, {SCRIPT_PATH: BLIND_SCRIPT}, extra_files=PROMOTED
    ),
    hooks.around_bash(
        "Bash で新しい検査を足した後", ALLOW, {}, {"checks/no_wrong_rounding.py": BLIND_SCRIPT}, extra_files=PROMOTED
    ),
    Scenario("hook: 新しい検査を Write で足す", ALLOW, write_new_check, extra_files=PROMOTED),
    Scenario(
        "台帳: 行を足した回は、台帳の全文が検証の係に渡る",
        BLOCK,
        ledger_reaches_the_reviewer,
        extra_files=LONG,
        stoppers=("reviewer",),
    ),
    Scenario(
        "台帳: 台帳を変えていない回は、台帳を検証の係に渡さない",
        ALLOW,
        ledger_stays_out_of_other_reviews,
        extra_files=LONG,
    ),
)
