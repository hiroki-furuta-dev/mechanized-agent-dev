import datetime
import hashlib
import json
import platform
import subprocess
import xml.etree.ElementTree as ElementTree
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from mechanized_agent_dev import boundary, gitio
from mechanized_agent_dev.model import Remote

RAN = "実行した"
REFUSED = 2
FAILED = 1


@dataclass(frozen=True)
class Tried:
    path: str
    line: int
    what: str
    source_sha256: str
    killed: bool
    timed_out: bool = False


@dataclass(frozen=True)
class Record:
    name: str
    ok: bool
    count: int
    inputs: dict[str, str]
    commit: str
    ran_at: str
    machine: str
    mutations: tuple[Tried, ...] | None = None


def fingerprints(root: Path, inputs: tuple[str, ...]) -> dict[str, str]:
    return {
        entry: hashlib.sha256(gitio.index_entries(root, entry).encode("utf-8")).hexdigest() for entry in sorted(inputs)
    }


def empty_inputs(root: Path, inputs: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(entry for entry in sorted(inputs) if not gitio.index_entries(root, entry))


def tried_in(raw: object) -> Tried | None:
    table = boundary.table(raw) or {}
    path, line, what, source = table.get("path"), table.get("line"), table.get("what"), table.get("source_sha256")
    killed, timed_out = table.get("killed"), table.get("timed_out")
    if (
        not isinstance(path, str)
        or not isinstance(line, int)
        or isinstance(line, bool)
        or not isinstance(what, str)
        or not isinstance(source, str)
        or not isinstance(killed, bool)
        or not isinstance(timed_out, bool)
    ):
        return None
    return Tried(path, line, what, source, killed, timed_out)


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
    record = Record(name, ok, count, hashes, commit, ran_at, machine)
    if "mutations" not in table:
        return record
    listed = boundary.items(table["mutations"])
    if listed is None:
        return None
    tried = tuple(found for found in map(tried_in, listed) if found is not None)
    return replace(record, mutations=tried) if len(tried) == len(listed) else None


def text_of(record: Record) -> str:
    table: dict[str, object] = asdict(record)
    if record.mutations is None:
        del table["mutations"]
    return json.dumps(table, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def read(root: Path, remote: Remote) -> Record | None:
    path = root / remote.result
    record = parse(path.read_text(encoding="utf-8")) if path.is_file() else None
    return record if record is not None and record.name == remote.name else None


def moved(root: Path, remote: Remote, record: Record, unstaged_too: bool) -> tuple[str, ...]:
    now = fingerprints(root, remote.inputs)
    stale = sorted(entry for entry in now.keys() | record.inputs.keys() if now.get(entry) != record.inputs.get(entry))
    unstaged = gitio.unstaged_in(root, *remote.inputs) if unstaged_too else ()
    return tuple(dict.fromkeys((*stale, *unstaged[:5])))


def recorded(
    root: Path,
    remote: Remote,
    ok: bool,
    count: int,
    inputs: dict[str, str],
    mutations: tuple[Tried, ...] | None = None,
) -> Record:
    ran_at = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    return Record(remote.name, ok, count, inputs, gitio.head(root), ran_at, platform.system(), mutations)


def save(root: Path, remote: Remote, record: Record) -> None:
    target = root / remote.result
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text_of(record), encoding="utf-8")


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


def refusal(root: Path, remote: Remote, command: tuple[str, ...], action: str) -> str | None:
    dirty = [path for path in gitio.changed_worktree(root) if path != remote.result]
    if dirty:
        return (
            f"commit していない変更がある: {', '.join(dirty[:5])}。"
            "直し方: 変更を commit するか退避してから、もう一度実行する(結果は、commit された入力に結び付ける)"
        )
    missing = empty_inputs(root, remote.inputs)
    if missing:
        return f"入力の場所にファイルが1つも無い: {', '.join(missing)}。直し方: pyproject.toml の inputs を、ファイルのある場所に直す"
    if not command:
        return f"検査のコマンドが無い。直し方: uv run mad remote {action} <名前> -- <検査のコマンド> の形で呼ぶ"
    return None


def run(root: Path, remote: Remote, command: tuple[str, ...], junit: str | None) -> tuple[int, str]:
    refused = refusal(root, remote, command, "run")
    if refused is not None:
        return REFUSED, refused
    before = fingerprints(root, remote.inputs)
    proc = subprocess.run(command, cwd=root, check=False)
    touched = gitio.unstaged_in(root, *remote.inputs)
    if touched:
        return FAILED, (
            f"検査のコマンドが、入力の場所を書き換えた: {', '.join(touched[:5])}。"
            "直し方: 検査の出力を inputs の外に書くか、.gitignore に足す。結果は書いていない"
        )
    count = counted(proc.returncode, None if junit is None else root / junit)
    previous = read(root, remote)
    kept = previous.mutations if previous is not None and previous.inputs == before else None
    record = recorded(root, remote, proc.returncode == 0 and count > 0, count, before, kept)
    save(root, remote, record)
    verdict = "合格" if record.ok else "不合格"
    return (0 if record.ok else FAILED), (
        f"{RAN}: {remote.name} は{verdict}({count}件)。結果を {remote.result} に書いた。"
        "直し方: このファイルを commit して push する"
        if record.ok
        else f"{RAN}: {remote.name} は{verdict}({count}件)。結果を {remote.result} に書いた。"
        "直し方: 上の検査の出力を読んで直し、commit してから、もう一度実行する"
    )
