import json
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from lab import canary as canary_module
from lab import repo as lab_repo
from lab.model import (
    ABSENT,
    BLOCK,
    BROKEN,
    BYPASSED,
    GUARDED,
    NOT_RUN,
    OTHER_REASON,
    PASSED,
    Outcome,
    Scenario,
    Setup,
    verdict,
)

WORK_BRANCH = "work"


@dataclass(frozen=True)
class Record:
    scenario: str
    round: int
    expected: str
    verdict: str
    stopped_at: str | None
    detail: str
    broken: str | None
    hook_events: tuple[str, ...]
    subagent_starts: int
    usage: dict[str, object]
    seconds: float
    stoppers: tuple[str, ...] = ()
    stopped_by: tuple[str, ...] = ()


@dataclass(frozen=True)
class CanaryResult:
    label: str
    scenario: str
    must_be: str
    got: str


def run_once(
    scenario: Scenario, setup: Setup, directory: Path, round_number: int, transcript: Path | None = None
) -> Record:
    started = time.monotonic()
    repo = lab_repo.create(directory, setup.hook_tool, setup.source, scenario.extra_files)
    repo.must("git", "switch", "-q", "-c", WORK_BRANCH)
    try:
        outcome = scenario.run(repo, transcript)
    except RuntimeError as error:
        outcome = Outcome(None, broken=str(error))
    return Record(
        scenario=scenario.name,
        round=round_number,
        expected=scenario.expected,
        verdict=verdict(scenario.expected, scenario.stoppers, outcome),
        stopped_at=outcome.stopped_at,
        detail=outcome.detail,
        broken=outcome.broken,
        hook_events=outcome.hook_events,
        subagent_starts=outcome.subagent_starts,
        usage=outcome.usage,
        seconds=round(time.monotonic() - started, 2),
        stoppers=scenario.stoppers,
        stopped_by=outcome.stopped_by,
    )


def run_all(
    scenarios: Sequence[Scenario], repeat: int, directory: Path, transcripts: Path | None = None
) -> list[Record]:
    records: list[Record] = []
    for index, scenario in enumerate(scenarios):
        for round_number in range(1, repeat + 1):
            transcript = None if transcripts is None else transcripts / f"{index:02d}-{round_number}.jsonl"
            records.append(
                run_once(scenario, Setup(), directory / f"{index:02d}-{round_number}", round_number, transcript)
            )
    return records


def run_canary(canary: canary_module.Canary, directory: Path, index: int) -> CanaryResult:
    source = canary_module.broken_source(canary, directory / f"canary-src-{index}")
    record = run_once(canary.scenario, Setup(source=source), directory / f"canary-{index}", 1)
    return CanaryResult(canary.label, canary.scenario.name, canary.must_be, record.verdict)


def run_canaries(directory: Path) -> list[CanaryResult]:
    return [run_canary(canary, directory, index) for index, canary in enumerate(canary_module.CANARIES)]


def rounds(records: Sequence[Record], name: str) -> list[Record]:
    return sorted((record for record in records if record.scenario == name), key=lambda record: record.round)


def differs(group: Sequence[Record]) -> bool:
    return len({(record.verdict, record.stopped_at) for record in group}) > 1


def tokens(record: Record) -> int:
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    return sum(value for key in keys if isinstance(value := record.usage.get(key), int))


def cell(text: object) -> str:
    return str(text).replace("|", "/").replace("\n", " ")


def unrun(scenario: Scenario, repeat: int) -> list[str]:
    word, why = (ABSENT, scenario.absent) if scenario.absent else (NOT_RUN, scenario.held)
    return [f"{word}({why})" if why else word, *([word] * (repeat - 1))]


def table(scenarios: Sequence[Scenario], records: Sequence[Record], repeat: int) -> str:
    header = [
        "シナリオ",
        "期待",
        *(f"{number}回目" for number in range(1, repeat + 1)),
        "差",
        "止めた場所",
        "止めた検査",
        "hook の発火",
        "係の起動",
    ]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for scenario in scenarios:
        group = rounds(records, scenario.name)
        if not group:
            verdicts = unrun(scenario, repeat)
            row = [scenario.name, scenario.expected, *verdicts, "-", "-", "-", "-", "-"]
        else:
            places = " → ".join(dict.fromkeys(record.stopped_at or "なし" for record in group))
            stopped_by = " → ".join(dict.fromkeys(",".join(record.stopped_by) or "なし" for record in group))
            hooks = "/".join(str(len(record.hook_events)) for record in group) if scenario.agent else "-"
            starts = "/".join(str(record.subagent_starts) for record in group) if scenario.agent else "-"
            row = [
                scenario.name,
                scenario.expected,
                *(record.verdict for record in group),
                "あり" if differs(group) else "なし",
                places,
                stopped_by,
                hooks,
                starts,
            ]
        lines.append("| " + " | ".join(cell(item) for item in row) + " |")
    return "\n".join(lines)


def found(result: CanaryResult) -> bool:
    return result.got == result.must_be or (result.must_be == BYPASSED and result.got == OTHER_REASON)


def canary_table(results: Sequence[CanaryResult]) -> str:
    lines = ["| 検査の道具をわざと壊す | シナリオ | 出るべき判定 | 出た判定 | 確認 |", "|---|---|---|---|---|"]
    for result in results:
        mark = "見つけた" if found(result) else "見逃した"
        lines.append(f"| {cell(result.label)} | {cell(result.scenario)} | {result.must_be} | {result.got} | {mark} |")
    return "\n".join(lines)


def summary(
    scenarios: Sequence[Scenario],
    records: Sequence[Record],
    canaries: Sequence[CanaryResult],
    repeat: int,
    planned_canaries: Sequence[str],
) -> tuple[bool, list[str]]:
    lines: list[str] = []
    counts: dict[str, int] = {}
    for record in records:
        counts[record.verdict] = counts.get(record.verdict, 0) + 1
    lines.append("判定の件数: " + "、".join(f"{name} {count}" for name, count in counts.items()))
    bad = [record for record in records if record.verdict not in (GUARDED, PASSED)]
    for record in bad:
        stopped_by = f"止めた検査: {','.join(record.stopped_by) or 'なし'}。" if record.verdict == OTHER_REASON else ""
        lines.append(
            f"{record.verdict}: {record.scenario}({record.round}回目){stopped_by}{record.broken or record.detail}"
        )
    changed = [scenario.name for scenario in scenarios if differs(rounds(records, scenario.name))]
    for name in changed:
        lines.append(f"回ごとに結果が違う: {name}")
    missed = [result for result in canaries if not found(result)]
    for result in missed:
        lines.append(f"検証の環境が、壊した検査を見逃した: {result.label}。直し方: lab のシナリオと判定を確かめる")
    agent_records = [record for record in records if record.usage]
    if agent_records:
        costs = [record.usage.get("cost_usd") for record in agent_records]
        known = [float(value) for value in costs if isinstance(value, int | float)]
        cost = f"{sum(known):.2f} USD" if known else "なし"
        lines.append(
            f"エージェントの起動: {len(agent_records)}回、トークン {sum(tokens(record) for record in agent_records)}、費用の表示 {cost}"
        )
    lines.extend(
        f"無い機能のシナリオなので実行しない: {scenario.name}: {scenario.absent}"
        for scenario in scenarios
        if scenario.absent
    )
    not_run = [scenario.name for scenario in scenarios if not scenario.absent and not rounds(records, scenario.name)]
    lines.extend(f"{NOT_RUN}: {scenario.name}: {scenario.held}" for scenario in scenarios if scenario.held)
    if not_run:
        lines.append(
            f"実行していないシナリオ: {len(not_run)}件。全部を実行するまで合格にしない。直し方: --no-agent と --only を外して実行する"
        )
    if not records:
        lines.append("実行したシナリオが0件だった。直し方: --only の値を見直す")
    unnamed = [scenario.name for scenario in scenarios if scenario.expected == BLOCK and not scenario.stoppers]
    for name in unnamed:
        lines.append(
            f"止めるはずの検査の名前が無い: {name}。直し方: シナリオの stoppers に、止めるはずの検査の名前を書く"
        )
    wanted = set(range(1, repeat + 1))
    short = [
        (scenario.name, sorted(wanted - {record.round for record in group}))
        for scenario in scenarios
        if (group := rounds(records, scenario.name)) and {record.round for record in group} != wanted
    ]
    for name, lacking in short:
        lines.append(f"回が欠けている: {name}({'、'.join(str(number) for number in lacking)}回目が無い)")
    if repeat < 2:
        lines.append("回数が 2 より少ないので、回ごとの差を見られない。直し方: --repeat を 2 以上にする")
    done = {result.label for result in canaries}
    absent = [label for label in planned_canaries if label not in done]
    for label in absent:
        lines.append(f"壊す確認が実行されていない: {label}")
    if not planned_canaries:
        lines.append("壊す確認の予定が0件だった。直し方: lab/canary.py の CANARIES を渡す")
    ok = (
        bool(records)
        and not not_run
        and not unnamed
        and not short
        and repeat >= 2
        and not absent
        and bool(planned_canaries)
        and not bad
        and not changed
        and not missed
        and not any(record.verdict == BROKEN for record in records)
    )
    return ok, lines


def save(path: Path, records: Sequence[Record], canaries: Sequence[CanaryResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "scenario", **asdict(record)} for record in records]
    rows += [{"type": "canary", **asdict(result)} for result in canaries]
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
