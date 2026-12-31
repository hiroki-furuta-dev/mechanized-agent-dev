import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from mechanized_agent_dev import gitio, remote, tools
from mechanized_agent_dev.checks import cpp_mutation, csharp_mutation, python_mutation
from mechanized_agent_dev.checks.mutation_tally import Mutant, digest, tally
from mechanized_agent_dev.checks.python_mutation import changed_lines, scratch, selected
from mechanized_agent_dev.model import Remote
from mechanized_agent_dev.remote import FAILED, RAN, REFUSED, Tried

TAIL = 15


@dataclass(frozen=True)
class Language:
    is_source: Callable[[str], bool]
    mutants: Callable[[str, str, frozenset[int] | None], list[Mutant]]
    limit: int


LANGUAGES = (
    Language(python_mutation.is_source, python_mutation.mutants, python_mutation.LIMIT),
    Language(cpp_mutation.is_source, cpp_mutation.mutants, cpp_mutation.LIMIT),
    Language(csharp_mutation.is_source, csharp_mutation.mutants, csharp_mutation.LIMIT),
)


@dataclass(frozen=True)
class Attempt:
    passed: bool
    timed_out: bool
    lines: tuple[str, ...]
    seconds: float = 0.0


def attempt(command: tuple[str, ...], directory: Path, timeout: float | None) -> Attempt:
    env = {key: value for key, value in os.environ.items() if key not in tools.REPOSITORY_VARIABLES}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started = time.monotonic()
    try:
        proc = tools.guarded(list(command), directory, env, timeout, None)
    except subprocess.TimeoutExpired:
        return Attempt(False, True, (f"{timeout:g} 秒で終わらなかった",))
    except OSError as error:
        return Attempt(False, False, (str(error),))
    lines = tuple((proc.stdout + proc.stderr).strip().splitlines()[-TAIL:])
    return Attempt(proc.returncode == 0, False, lines, time.monotonic() - started)


def candidates(root: Path, directory: Path, declared: Remote, before: str | None) -> tuple[list[Mutant], list[Mutant]]:
    everything, picked = list[Mutant](), list[Mutant]()
    for language in LANGUAGES:
        found = list[Mutant]()
        for path in declared.mutation:
            source = csharp_mutation.read(directory / path) if language.is_source(path) else None
            if source is not None:
                lines = None if before is None else changed_lines(root, before, "HEAD", path)
                found.extend(language.mutants(path, source, lines))
        everything.extend(found)
        picked.extend(selected(found, (declared,), language.limit))
    return everything, picked


def tried(directory: Path, mutant: Mutant, command: tuple[str, ...], timeout: float) -> Tried:
    target = directory / mutant.path
    original = target.read_text(encoding="utf-8")
    target.write_text(mutant.source, encoding="utf-8")
    try:
        found = attempt(command, directory, timeout)
    finally:
        target.write_text(original, encoding="utf-8")
    return Tried(mutant.path, mutant.line, mutant.what, digest(mutant), not found.passed, found.timed_out)


def unsound(found: Attempt, timeout: float, when: str) -> str:
    said = "\n".join(found.lines)
    way = (
        f"pyproject.toml の mutation_timeout(今は {timeout:g} 秒)を、変えないコードの検査が終わる長さに延ばす"
        if found.timed_out
        else "上の出力を読んで直す。リポジトリの中で通るなら、ファイルの写しの上でも通るように、"
        "git の管理の外のファイル、.git、前の実行の残りに頼らないようにする"
    )
    return (
        f"{said}\n{when}、変えないコードで検査のコマンドが通らないので、変異を見つけたかを確かめられない。"
        f"結果は書いていない。直し方: {way}"
    )


def examined(
    directory: Path, picked: list[Mutant], command: tuple[str, ...], timeout: float
) -> tuple[Tried, ...] | str:
    first = attempt(command, directory, None)
    if first.passed and first.seconds > timeout:
        first = attempt(command, directory, timeout)
    if not first.passed:
        return unsound(first, timeout, "変異を試す前に")
    found = tuple(tried(directory, mutant, command, timeout) for mutant in picked)
    last = attempt(command, directory, timeout)
    return found if last.passed else unsound(last, timeout, "変異を試した後に")


def record_of(root: Path, declared: Remote, mutations: tuple[Tried, ...]) -> remote.Record:
    inputs = remote.fingerprints(root, declared.inputs)
    previous = remote.read(root, declared)
    if previous is not None and previous.inputs == inputs:
        return replace(previous, mutations=mutations)
    return remote.recorded(root, declared, True, 1, inputs, mutations)


def report(declared: Remote, mutations: tuple[Tried, ...], notes: tuple[str, ...]) -> tuple[int, str]:
    alive = [found for found in mutations if not found.killed]
    late = sum(found.timed_out for found in mutations)
    counts = (
        f"{RAN}: {declared.name} の変異 {len(mutations)} 件のうち、落ちた {len(mutations) - len(alive)} 件"
        f"(時間切れ {late} 件を含む)、生き残り {len(alive)} 件。結果を {declared.result} に書いた"
    )
    if not alive:
        return 0, "\n".join((*notes, f"{counts}。直し方: このファイルを commit して push する"))
    places = (f"変えても検査が落ちない: {found.path}:{found.line} {found.what}" for found in alive)
    fix = (
        "直し方: 示された行を、示されたとおりに変えると結果が変わる試験を、この検査に足す。"
        "振る舞いを持たない行なら、その行を消す。commit してから、もう一度実行する"
    )
    return FAILED, "\n".join((*places, *notes, f"{counts}。{fix}"))


def run(root: Path, declared: Remote, command: tuple[str, ...], base: str | None) -> tuple[int, str]:
    if not declared.mutation:
        return REFUSED, (
            f"[tool.mad.remote.{declared.name}] に mutation が無いか、空になっている。"
            "直し方: 変異を試すファイルを mutation = [ファイル…] に書く"
        )
    refused = remote.refusal(root, declared, command, "mutate")
    if refused is not None:
        return REFUSED, refused
    before = None if base is None else gitio.merge_base(root, base)
    with scratch(root, "HEAD") as directory:
        if directory is None:
            return REFUSED, "commit された中身を取り出せない。直し方: git archive HEAD が通る状態にする"
        everything, picked = candidates(root, directory, declared, before)
        if not picked:
            return REFUSED, (
                "試す変異が1つも無い。結果は書いていない。"
                "直し方: --base を付けたなら、mutation のファイルを変える前の commit を渡すか、--base を外してファイル全体を試す。"
                "mutation に書いたファイルに演算子や数が無いなら、確かめる変異は無いので、このコマンドは要らない"
            )
        found = examined(directory, picked, command, declared.mutation_timeout)
    if isinstance(found, str):
        return FAILED, found
    remote.save(root, declared, record_of(root, declared, found))
    return report(declared, found, tally(everything, len(picked), len(picked), (), None))
