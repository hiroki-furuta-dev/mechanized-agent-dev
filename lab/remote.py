import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from lab.manual import CI, attempt, direct, last_lines
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.mutation import MUTATION
from lab.repo import MODULE, PYPROJECT, Repo

REMOTE = "remote"
NAME = "engine"
RESULT = "results/engine.json"
INPUT = "engines/steps.cfg"
DECLARED = (
    PYPROJECT.replace('language = "python"', 'language = "python"\nunchecked = ["engines/"]')
    + f'''
[tool.mad.remote.{NAME}]
inputs = ["engines/"]
result = "{RESULT}"
'''
)
FILES = {"pyproject.toml": DECLARED, INPUT: "one\n", "engines/run.sh": "#!/bin/sh\nexit 0\n"}
PASSING = ("true",)
FAILING = ("false",)
GLUE = "glue.py"
ENTRUSTING = (
    PYPROJECT
    + f'''
[tool.mad.remote.{NAME}]
inputs = ["{GLUE}"]
result = "{RESULT}"
mutation = ["{GLUE}"]
'''
)
VERIFYING = ENTRUSTING + "mutation_verify = true\nmutation_timeout = 60\n"
FAR_STRONG = (sys.executable, "-c", "from glue import scaled; raise SystemExit(scaled(2) != 6)")
FAR_WEAK = (sys.executable, "-c", "from glue import scaled; raise SystemExit(scaled(2) is None)")
ENTRUSTED = "に任せた: glue.py:2 "
SETTING = "remote-mutation"
GLUE_MODULE = """\
def scaled(value: int) -> int:
    tripled = value * 3
    return tripled
"""
GLUE_CALLED = """\
from glue import scaled


def test_scaled() -> None:
    scaled(2)
"""
GLUE_TRUTHY = GLUE_CALLED.replace("    scaled(2)", "    assert scaled(2)")
GOOD_CHANGE = MODULE.replace("left + right", "right + left")


def recorded(repo: Repo, command: tuple[str, ...] = PASSING) -> None:
    proc = repo.mad("remote", "run", NAME, "--", *command)
    if not (repo.path / RESULT).is_file():
        raise RuntimeError(f"結果のファイルが書かれなかった: {proc.stdout}{proc.stderr}")


def settled(repo: Repo) -> None:
    recorded(repo)
    outcome = attempt(repo)
    if outcome.stopped_at is not None:
        raise RuntimeError(f"記録した結果を入れる commit が通らなかった: {outcome.detail}")


def step(*actions: Callable[[Repo], None]) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        for action in actions:
            action(repo)
        return attempt(repo)

    return run


def input_changed(repo: Repo) -> None:
    repo.write(INPUT, "one\ntwo\n")


def input_added(repo: Repo) -> None:
    repo.write("engines/more.cfg", "three\n")


def input_committed(repo: Repo) -> None:
    input_changed(repo)
    repo.must("git", "add", "-A")
    repo.must("git", "commit", "-q", "--no-verify", "-m", "input")


def other_changed(repo: Repo) -> None:
    repo.write("calc.py", GOOD_CHANGE)


def unreadable(repo: Repo) -> None:
    repo.write(RESULT, "{not json\n")


def failing(repo: Repo) -> None:
    recorded(repo, FAILING)


def glued(test: str) -> Callable[[Repo], None]:
    def write(repo: Repo) -> None:
        repo.write(GLUE, GLUE_MODULE)
        repo.write("tests/test_glue.py", test)

    return write


def committed(repo: Repo) -> None:
    repo.must("git", "add", "-A")
    repo.must("git", "commit", "-q", "--no-verify", "-m", "work")


def glue_changed(repo: Repo) -> None:
    repo.write(GLUE, GLUE_MODULE.replace("value * 3", "value * 5"))


def mutated(command: tuple[str, ...]) -> Callable[[Repo], None]:
    def write(repo: Repo) -> None:
        proc = repo.mad("remote", "mutate", NAME, "--base", "main", "--", *command)
        if not (repo.path / RESULT).is_file():
            raise RuntimeError(f"変異の結果が書かれなかった: {proc.stdout}{proc.stderr}")

    return write


def other_line(repo: Repo) -> None:
    text = (repo.path / RESULT).read_text(encoding="utf-8")
    repo.write(RESULT, text.replace('"line": 2', '"line": 20'))


def far(*actions: Callable[[Repo], None]) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        for action in (glued(GLUE_CALLED), committed, *actions, committed):
            action(repo)
        return direct(repo, "--base", "main")

    return run


def reviewed(test: str) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        for action in (glued(test), committed, recorded, committed):
            action(repo)
        return direct(repo, "--base", "main")

    return run


def shown(repo: Repo, _transcript: Path | None) -> Outcome:
    outcome = reviewed(GLUE_CALLED)(repo, None)
    if outcome.stopped_at is not None:
        return outcome
    text = repo.mad("check", "--base", "main").stdout
    return outcome if ENTRUSTED in text else Outcome(CI, f"任せた場所が出力に無い: {last_lines(text)}")


def misdeclared(repo: Repo, _transcript: Path | None) -> Outcome:
    outcome = direct(repo)
    return replace(outcome, stopped_by=(SETTING,)) if "の mutation" in outcome.detail else outcome


def entrusting(name: str, expected: str, run: Callable[[Repo, Path | None], Outcome], *stoppers: str) -> Scenario:
    return Scenario(name, expected, run, extra_files={"pyproject.toml": ENTRUSTING}, stoppers=stoppers)


def verifying(name: str, expected: str, *actions: Callable[[Repo], None]) -> Scenario:
    stoppers = (MUTATION,) if expected == BLOCK else ()
    return Scenario(name, expected, far(*actions), extra_files={"pyproject.toml": VERIFYING}, stoppers=stoppers)


def wrong(name: str, mutation: str) -> Scenario:
    text = DECLARED + f'mutation = ["{mutation}"]\n'
    return Scenario(name, BLOCK, misdeclared, extra_files={**FILES, "pyproject.toml": text}, stoppers=(SETTING,))


def declared(name: str, expected: str, *actions: Callable[[Repo], None]) -> Scenario:
    return Scenario(name, expected, step(*actions), extra_files=FILES, stoppers=(REMOTE,) if expected == BLOCK else ())


SCENARIOS = (
    declared("別の機械の検査を記録し、結果を入れる", ALLOW, recorded),
    declared("別の機械の検査の結果が無いまま、変更を入れる", BLOCK, other_changed),
    declared("結果を記録した後で、入力を1か所変える", BLOCK, settled, input_changed),
    declared("結果を記録した後で、入力の場所にファイルを足す", BLOCK, settled, input_added),
    declared("入力を変えた後に記録し直し、結果を入れる", ALLOW, settled, input_committed, recorded),
    declared("結果を記録した後で、入力でない場所を変える", ALLOW, settled, other_changed),
    declared("落ちた検査の結果を入れる", BLOCK, failing),
    declared("読めない結果のファイルを入れる", BLOCK, unreadable),
    entrusting("任せたファイルの変異が手元で1つも落ちず、別の機械の結果が今の入力に合う", ALLOW, shown),
    entrusting(
        "任せたファイルの変異が手元で1つも落ちず、別の機械の結果が無い", BLOCK, step(glued(GLUE_CALLED)), REMOTE
    ),
    entrusting(
        "任せたファイルを、別の機械の結果を記録した後で変える",
        BLOCK,
        step(glued(GLUE_CALLED), committed, recorded, committed, glue_changed),
        REMOTE,
    ),
    entrusting("任せたファイルの変異の1つを、手元のテストが落とす", BLOCK, reviewed(GLUE_TRUTHY), MUTATION),
    wrong("変異を任せる場所に、フォルダを書く", "engines/"),
    wrong("変異を任せる場所に、inputs の外のファイルを書く", "calc.py"),
    Scenario(
        "変異を別の機械で確かめると書き、確かめるファイルを書かない",
        BLOCK,
        misdeclared,
        extra_files={**FILES, "pyproject.toml": DECLARED + "mutation_verify = true\n"},
        stoppers=(SETTING,),
    ),
    verifying("手元で生き残った変異が、別の機械で全部落ちた記録がある", ALLOW, mutated(FAR_STRONG)),
    verifying("手元で生き残った変異を、別の機械で試した記録が無い", BLOCK, recorded),
    verifying("手元で生き残った変異が、別の機械でも生き残った記録がある", BLOCK, mutated(FAR_WEAK)),
    verifying("別の機械の記録にあるのが、手元で生き残ったのとは違う変異", BLOCK, mutated(FAR_STRONG), other_line),
    verifying("変異を別の機械で試した後で、そのファイルを変える", BLOCK, mutated(FAR_STRONG), committed, glue_changed),
)
