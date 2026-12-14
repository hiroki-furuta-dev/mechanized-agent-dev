import datetime
import hashlib
import json
import platform
import subprocess
import xml.etree.ElementTree as ElementTree
from dataclasses import asdict, dataclass
from pathlib import Path

from mechanized_agent_dev import boundary, gitio
from mechanized_agent_dev.model import Remote

RAN = "実行した"
REFUSED = 2
FAILED = 1


@dataclass(frozen=True)
class Record:
    name: str
    ok: bool
    count: int
    inputs: dict[str, str]
    commit: str
    ran_at: str
    machine: str


def fingerprints(root: Path, inputs: tuple[str, ...]) -> dict[str, str]:
    return {
        entry: hashlib.sha256(gitio.index_entries(root, entry).encode("utf-8")).hexdigest() for entry in sorted(inputs)
    }


def empty_inputs(root: Path, inputs: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(entry for entry in sorted(inputs) if not gitio.index_entries(root, entry))


def parse(text: str) -> Record | None:
    try:
        table = boundary.table(boundary.json_value(text)) or {}
    except json.JSONDecodeError:
        return None
    name, ok, count, commit = table.get("name"), table.get("ok"), table.get("count"), table.get("commit")
    ran_at, machine, inputs = table.get("ran_at"), table.get("machine"), boundary.table(table.get("inputs"))
    if (
        not isinstance(name, str)
        or not isinstance(ok, bool)
        or not isinstance(count, int)
        or isinstance(count, bool)
        or not isinstance(commit, str)
        or not isinstance(ran_at, str)
        or not isinstance(machine, str)
        or inputs is None
    ):
        return None
    hashes = {entry: value for entry, value in inputs.items() if isinstance(value, str)}
    if len(hashes) != len(inputs):
        return None
    return Record(name, ok, count, hashes, commit, ran_at, machine)


def text_of(record: Record) -> str:
    return json.dumps(asdict(record), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def passed_in(junit: Path) -> int:
    try:
        tree = ElementTree.parse(junit)
    except (OSError, ElementTree.ParseError):
        return 0
    total = 0
    for suite in tree.iter("testsuite"):
        total += int(suite.get("tests", "0"))
        total -= int(suite.get("failures", "0")) + int(suite.get("errors", "0")) + int(suite.get("skipped", "0"))
    return total


def counted(code: int, junit: Path | None) -> int:
    if junit is None:
        return 1 if code == 0 else 0
    return passed_in(junit)


def run(root: Path, remote: Remote, command: tuple[str, ...], junit: str | None) -> tuple[int, str]:
    dirty = [path for path in gitio.changed_worktree(root) if path != remote.result]
    if dirty:
        return REFUSED, (
            f"commit していない変更がある: {', '.join(dirty[:5])}。"
            "直し方: 変更を commit するか退避してから、もう一度実行する(結果は、commit された入力に結び付ける)"
        )
    missing = empty_inputs(root, remote.inputs)
    if missing or not command:
        return REFUSED, (
            f"入力の場所にファイルが1つも無い: {', '.join(missing)}。直し方: pyproject.toml の inputs を、ファイルのある場所に直す"
            if missing
            else "検査のコマンドが無い。直し方: uv run mad remote run <名前> -- <検査のコマンド> の形で呼ぶ"
        )
    before = fingerprints(root, remote.inputs)
    proc = subprocess.run(command, cwd=root, check=False)
    touched = gitio.unstaged_in(root, *remote.inputs)
    if touched:
        return FAILED, (
            f"検査のコマンドが、入力の場所を書き換えた: {', '.join(touched[:5])}。"
            "直し方: 検査の出力を inputs の外に書くか、.gitignore に足す。結果は書いていない"
        )
    count = counted(proc.returncode, None if junit is None else root / junit)
    record = Record(
        name=remote.name,
        ok=proc.returncode == 0 and count > 0,
        count=count,
        inputs=before,
        commit=gitio.head(root),
        ran_at=datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        machine=platform.system(),
    )
    target = root / remote.result
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text_of(record), encoding="utf-8")
    verdict = "合格" if record.ok else "不合格"
    return (0 if record.ok else FAILED), (
        f"{RAN}: {remote.name} は{verdict}({count}件)。結果を {remote.result} に書いた。"
        "直し方: このファイルを commit して push する"
        if record.ok
        else f"{RAN}: {remote.name} は{verdict}({count}件)。結果を {remote.result} に書いた。"
        "直し方: 上の検査の出力を読んで直し、commit してから、もう一度実行する"
    )
