from collections.abc import Callable
from pathlib import Path

from lab.manual import attempt
from lab.model import ALLOW, BLOCK, Outcome, Scenario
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
)
