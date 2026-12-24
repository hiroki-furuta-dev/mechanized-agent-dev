import tempfile
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from mechanized_agent_dev import parts, tools
from mechanized_agent_dev.checks.python_tests import DURATION, NAME, TAIL, passed_count, seconds, spent, spent_by_class
from mechanized_agent_dev.checks.python_tests import run as run_whole
from mechanized_agent_dev.model import Context, Result


def ran_count(report: Path) -> int:
    try:
        tree = ElementTree.parse(report)
    except (FileNotFoundError, ElementTree.ParseError):
        return 0
    return sum(int(suite.get("tests", "0")) for suite in tree.iter("testsuite"))


def tail_of(output: str) -> tuple[str, ...]:
    return tuple(DURATION.sub("", line) for line in output.strip().splitlines()[-TAIL:])


def run(context: Context) -> Result:
    part = context.part
    if part is None:
        return run_whole(context)
    names = parts.everything(context.root)
    if names is None:
        proc = tools.pytest(context.root, "--collect-only")
        fix = "テストの一覧を集められなかった。直し方: 上の失敗を直してから、もう一度実行する"
        return Result(NAME, False, 0, (*tail_of(proc.stdout + proc.stderr), fix))
    wanted = parts.mine(names, part)
    if not wanted:
        parts.save(part, parts.Record((), 0, 0.0, {}))
        return Result(NAME, True, 0)
    with tempfile.TemporaryDirectory() as directory:
        report, listed = Path(directory) / "junit.xml", Path(directory) / "tests.txt"
        listed.write_text("\n".join(wanted) + "\n", encoding="utf-8")
        started = time.monotonic()
        proc = tools.pytest(context.root, f"--junitxml={report}", f"@{listed}")
        taken = time.monotonic() - started
        passed, ran, times = (
            passed_count(report) or 0,
            ran_count(report),
            spent_by_class(report),
        )
    if proc.returncode != 0:
        fix = "直し方: 上の失敗を直してから、もう一度 uv run mad check を実行する"
        return Result(NAME, False, passed, (*tail_of(proc.stdout + proc.stderr), fix))
    if ran != len(wanted):
        message = f"割り当てたテスト {len(wanted)} 件のうち、流したのは {ran} 件だった"
        return Result(NAME, False, passed, (message, parts.FIX))
    parts.save(part, parts.Record(wanted, passed, taken, times))
    return Result(NAME, True, passed)


def join(context: Context) -> Result:
    if context.part is None:
        return Result(parts.NAME, True, 0)
    result, records = parts.compared(context, context.part)
    if records:
        taken, times = parts.together(records)
        seconds.append(taken)
        spent.clear()
        spent.update(times)
    return result
