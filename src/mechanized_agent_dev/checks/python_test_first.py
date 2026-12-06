import ast
import io
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from mechanized_agent_dev import gitio
from mechanized_agent_dev.checks.python_test_strength import after_source, is_test_file
from mechanized_agent_dev.model import Context, Result

NAME = "test-first"
FIX = (
    "直し方: 新しいテストは、今回の変更が無いと落ちるものにする(変更の前のコードに当てて、落ちることを確かめてある)。"
    "既にある振る舞いのテストを足すだけなら、ソースの変更とは別の commit に分ける"
)


def test_names(source: str | None) -> set[str]:
    if source is None:
        return set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    return {node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")}


def new_tests(context: Context) -> dict[str, tuple[str, set[str]]]:
    found: dict[str, tuple[str, set[str]]] = {}
    for path in context.changed:
        if not is_test_file(path):
            continue
        source = after_source(context, path)
        names = test_names(source) - test_names(gitio.show(context.root, f"{context.before_ref}:{path}"))
        if source is not None and names:
            found[path] = (source, names)
    return found


def passed_on(directory: Path, selected: list[str]) -> set[str]:
    report = directory / ".mad-test-first.xml"
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}", *selected],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        tree = ElementTree.parse(report)
    except (FileNotFoundError, ElementTree.ParseError):
        return set()
    return {str(case.get("name")) for case in tree.iter("testcase") if len(case) == 0}


def run(context: Context) -> Result:
    sources_changed = any(path.endswith(".py") and not is_test_file(path) for path in context.changed)
    tests = new_tests(context)
    total = sum(len(names) for _, names in tests.values())
    if not sources_changed or not tests:
        return Result(NAME, True, 0)
    before = gitio.archive(context.root, context.before_ref)
    if before is None:
        return Result(NAME, True, 0)
    with tempfile.TemporaryDirectory() as directory:
        with tarfile.open(fileobj=io.BytesIO(before)) as tar:
            tar.extractall(directory, filter="data")
        for path, (source, _) in tests.items():
            target = Path(directory) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source, encoding="utf-8")
        selected = [f"{path}::{name}" for path, (_, names) in tests.items() for name in sorted(names)]
        passed = passed_on(Path(directory), selected)
    wanted = {name for _, names in tests.values() for name in names}
    hits = sorted(passed & wanted)
    if not hits:
        return Result(NAME, True, total)
    messages = tuple(f"新しいテストが、変更の前のコードでも通る: {name}" for name in hits)
    return Result(NAME, False, total, (*messages, FIX))
