import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lab.repo import INHERITED_PREFIXES, TEMPLATE_ROOT, uv_path
from mechanized_agent_dev import tools

MODULE = "def add(left: int, right: int) -> int:\n    return left + right\n"
TEST = "from calc import add\n\n\ndef test_足し算() -> None:\n    assert add(2, 3) == 5\n"
TWICE = "def twice(value: int) -> int:\n    return value * 2\n"
TWICE_TEST = "from twice import twice\n\n\ndef test_2倍() -> None:\n    assert twice(3) == 6\n"
REMOTE = "\n[tool.mad.remote.engine]\ninputs = ['calc.py']\nresult = 'results/engine.json'\n"
PARENT = (
    "import pathlib, subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(90)'])\n"
    "pathlib.Path('pid.txt').write_text(str(child.pid))\n"
    "time.sleep(90)\n"
)
LIMIT = 5.0
TAIL = 12
LEFT_OUT = (*INHERITED_PREFIXES, "VIRTUAL_ENV", "UV_PROJECT")
IDENTITY = {
    "GIT_AUTHOR_NAME": "probe",
    "GIT_AUTHOR_EMAIL": "probe@example.invalid",
    "GIT_COMMITTER_NAME": "probe",
    "GIT_COMMITTER_EMAIL": "probe@example.invalid",
}


@dataclass(frozen=True)
class Row:
    name: str
    ok: bool
    note: str


@dataclass(frozen=True)
class Place:
    path: Path

    def run(self, *command: str) -> tuple[int, str]:
        env = {key: value for key, value in os.environ.items() if not key.startswith(LEFT_OUT)} | IDENTITY
        proc = subprocess.run(
            command, cwd=self.path, env=env, stdin=subprocess.DEVNULL, capture_output=True, check=False
        )
        return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", "replace")

    def mad(self, *arguments: str) -> tuple[int, str]:
        return self.run(uv_path(), "run", "mad", *arguments)

    def write(self, name: str, text: str) -> None:
        (self.path / name).parent.mkdir(parents=True, exist_ok=True)
        (self.path / name).write_text(text, encoding="utf-8", newline="\n")

    def commit(self) -> tuple[int, str]:
        code, text = self.run("git", "add", "-A")
        return (code, text) if code != 0 else self.run("git", "commit", "-q", "--no-verify", "-m", "work")


def private_words(directory: Path) -> list[str]:
    home = Path.home()
    paths = [
        form for path in (directory, directory.resolve(), TEMPLATE_ROOT, home) for form in (str(path), path.as_posix())
    ]
    return [*paths, home.name, platform.node(), platform.node().partition(".")[0]]


def masked(text: str, words: list[str]) -> str:
    for word in sorted({word for word in words if word}, key=lambda word: (-len(word), word)):
        text = re.sub(re.escape(word), "***", text, flags=re.IGNORECASE)
    return text


def judged(name: str, found: tuple[int, str], code: int, *wanted: str) -> Row:
    got, text = found
    absent = [part for part in wanted if part not in text]
    if got == code and not absent:
        return Row(name, True, "")
    tail = "\n".join(text.strip().splitlines()[-TAIL:])
    return Row(name, False, f"終了コード {got}(期待は {code})、無い文: {absent or 'なし'}\n{tail}")


def prepared(place: Place) -> Row:
    steps = (
        ("git", "init", "-q", "-b", "main", "."),
        ("git", "config", "core.autocrlf", "false"),
        ("git", "config", "commit.gpgsign", "false"),
        (uv_path(), "init", "-q", "--bare", "--name", "machine-probe", "--python", "3.12"),
        (uv_path(), "add", "-q", "--dev", "pytest", f"mechanized-agent-dev @ {TEMPLATE_ROOT.as_uri()}"),
    )
    for step in steps:
        found = place.run(*step)
        if found[0] != 0:
            return judged("準備", found, 0)
    return Row("準備", True, "")


def started(place: Place) -> Row:
    found = place.mad("init")
    if found[0] == 0:
        with (place.path / "pyproject.toml").open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(REMOTE)
        place.commit()
    return judged("1 mad init", found, 0, "残りの手順")


def recorded(place: Place) -> Row:
    place.write("calc.py", MODULE)
    place.write("tests/test_calc.py", TEST)
    place.commit()
    return judged(
        "2 mad remote run", place.mad("remote", "run", "engine", "--", "git", "--version"), 0, "engine は合格"
    )


def passing(place: Place) -> Row:
    place.write("twice.py", TWICE)
    place.write("tests/test_twice.py", TWICE_TEST)
    wanted = ("ok types", "ok pytest 2件", "ok test-first 1件", "ok mutation", "ok remote 1件", *tools.gaps())
    return judged("3 mad check(合格するはず)", place.mad("check"), 0, *wanted)


def failing(place: Place) -> Row:
    place.write("tests/test_calc.py", TEST.replace("== 5", "== 6"))
    return judged("4 mad check(pytest が落ちるはず)", place.mad("check"), 1, "NG pytest", "test_足し算", "不合格")


def listed_by_windows(pid: int) -> bool:
    found = subprocess.run(["tasklist", "/NH", "/FI", f"PID eq {pid}"], capture_output=True, check=False)
    return str(pid).encode() in found.stdout


def listed_by_unix(pid: int) -> bool:
    found = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, check=False)
    return found.stdout.strip()[:1] not in (b"", b"Z")


def alive(pid: int) -> bool:
    return listed_by_windows(pid) if os.name == "nt" else listed_by_unix(pid)


def limited(place: Place) -> Row:
    name = "5 時間の上限で、子のプロセスごと止める"
    began = time.monotonic()
    try:
        tools.guarded([sys.executable, "-c", PARENT], place.path, dict(os.environ), LIMIT, None)
    except subprocess.TimeoutExpired:
        spent = time.monotonic() - began
        time.sleep(1.0)
        left = alive(int((place.path / "pid.txt").read_text(encoding="utf-8")))
        return Row(name, not left, "子のプロセスが残っている" if left else f"{spent:.0f} 秒で止まった")
    return Row(name, False, "時間の上限が働かなかった")


STEPS: tuple[Callable[[Place], Row], ...] = (prepared, started, recorded, passing, failing, limited)


def tried(step: Callable[[Place], Row], place: Place) -> Row:
    try:
        return step(place)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        return Row(step.__name__, False, f"{type(error).__name__}: {error}")


def table(rows: list[tuple[Row, float]], words: list[str]) -> str:
    lines = [f"環境: {platform.system()} {platform.release()}、Python {platform.python_version()}"]
    for row, spent in rows:
        lines.append(f"{'合格' if row.ok else '不合格'} | {row.name} | {spent:.0f} 秒")
        lines.extend(f"    {line}" for line in masked(row.note, words).splitlines())
    good = sum(row.ok for row, _spent in rows)
    lines.append(f"まとめ: {len(STEPS)} 件のうち {good} 件が合格")
    return "\n".join(lines)


def main() -> int:
    rows = list[tuple[Row, float]]()
    with tempfile.TemporaryDirectory(prefix="mad-probe-", ignore_cleanup_errors=True) as name:
        for step in STEPS:
            began = time.monotonic()
            row = tried(step, Place(Path(name)))
            rows.append((row, time.monotonic() - began))
            if step is prepared and not row.ok:
                break
        print(table(rows, private_words(Path(name))))
    return 0 if len(rows) == len(STEPS) and all(row.ok for row, _spent in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
