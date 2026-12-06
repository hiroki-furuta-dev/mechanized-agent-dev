import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from mechanized_agent_dev.model import Context, Result

NAME = "pytest"
TAIL = 40
DURATION = re.compile(r" in \d+(\.\d+)?s( \(\d+:\d+:\d+\))?")


def passed_count(report: Path) -> int | None:
    try:
        tree = ElementTree.parse(report)
    except (FileNotFoundError, ElementTree.ParseError):
        return None
    total = 0
    for suite in tree.iter("testsuite"):
        total += int(suite.get("tests", "0"))
        total -= int(suite.get("failures", "0")) + int(suite.get("errors", "0")) + int(suite.get("skipped", "0"))
    return total


def run(context: Context) -> Result:
    with tempfile.TemporaryDirectory() as directory:
        report = Path(directory) / "junit.xml"
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}"],
            cwd=context.root,
            capture_output=True,
            text=True,
        )
        passed = passed_count(report)
    tail = tuple(DURATION.sub("", line) for line in (proc.stdout + proc.stderr).strip().splitlines()[-TAIL:])
    if passed is None:
        return Result(
            NAME,
            False,
            0,
            (
                *tail,
                "pytest の結果を読めなかった。直し方: uv add --dev pytest で pytest を入れ、uv run pytest が動くことを確かめる",
            ),
        )
    if passed == 0:
        return Result(
            NAME,
            False,
            0,
            (
                *tail,
                "合格したテストが0件だった。直し方: tests/ に test_*.py を足し、少なくとも1件が実行されて合格するようにする。"
                "skip と xfail は合格に数えない",
            ),
        )
    if proc.returncode != 0:
        return Result(
            NAME, False, passed, (*tail, "直し方: 上の失敗を直してから、もう一度 uv run mad check を実行する")
        )
    return Result(NAME, True, passed)
