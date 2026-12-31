import datetime
import json
import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from mechanized_agent_dev import boundary, gitio

LOG_FILE = "mad-runs.jsonl"
SHORT = 7
MISSING = "不明"
BROKEN_FIX = "直し方: 記録のファイルのその行を読み、直すか消す(書き込みの途中で止まると、行が途中で切れる)"


@dataclass(frozen=True)
class Record:
    at: str
    name: str
    ok: bool
    stopped_at: str | None
    reason: str
    start_commit: str
    end_commit: str
    seconds: float
    failed_checks: tuple[str, ...] = ()
    details: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    turns: int | None = None
    tokens: int | None = None
    cost_usd: float | None = None
    said: str = ""
    glossary: tuple[str, ...] = ()
    branch: str = ""
    review: tuple[str, ...] = ()


@dataclass(frozen=True)
class Log:
    records: tuple[Record, ...]
    broken: tuple[int, ...]


@dataclass(frozen=True)
class Summary:
    since: str
    until: str
    total: int
    passed: int
    failed: int
    pass_rate: float | None
    stopped_at: dict[str, int]
    failed_checks: dict[str, int]
    cost_usd: float
    cost_unknown: int
    tokens: int
    tokens_unknown: int
    seconds: float
    average_seconds: float | None
    failures: tuple[dict[str, str], ...]
    broken_lines: tuple[int, ...]


def default_log(root: Path) -> Path:
    return gitio.common_dir(root) / LOG_FILE


def whole(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def amount(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def moment(text: str) -> datetime.datetime | None:
    try:
        found = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    return found if found.tzinfo is not None else None


def parse(text: str) -> Record | None:
    try:
        table = boundary.table(boundary.json_value(text)) or {}
    except json.JSONDecodeError:
        return None
    at, name, ok, reason = table.get("at"), table.get("name"), table.get("ok"), table.get("reason")
    stopped_at, said = table.get("stopped_at"), table.get("said")
    start, end, seconds = table.get("start_commit"), table.get("end_commit"), amount(table.get("seconds"))
    failed, details = boundary.strings(table.get("failed_checks")), boundary.strings(table.get("details"))
    changed, unresolved = boundary.strings(table.get("changed")), boundary.strings(table.get("unresolved"))
    warnings, branch = boundary.strings(table.get("warnings")), table.get("branch", "")
    glossary = boundary.strings(table.get("glossary", list[object]()))
    review = boundary.strings(table.get("review", list[object]()))
    if (
        not isinstance(at, str)
        or moment(at) is None
        or not isinstance(name, str)
        or not isinstance(ok, bool)
        or not isinstance(reason, str)
        or not isinstance(said, str)
        or not isinstance(start, str)
        or not isinstance(end, str)
        or not (stopped_at is None if ok else isinstance(stopped_at, str))
        or seconds is None
        or failed is None
        or details is None
        or changed is None
        or unresolved is None
        or warnings is None
        or glossary is None
        or not isinstance(branch, str)
        or review is None
    ):
        return None
    return Record(
        at=at,
        name=name,
        ok=ok,
        stopped_at=stopped_at if isinstance(stopped_at, str) else None,
        reason=reason,
        start_commit=start,
        end_commit=end,
        seconds=seconds,
        failed_checks=failed,
        details=details,
        changed=changed,
        unresolved=unresolved,
        warnings=warnings,
        turns=whole(table.get("turns")),
        tokens=whole(table.get("tokens")),
        cost_usd=amount(table.get("cost_usd")),
        said=said,
        glossary=glossary,
        branch=branch,
        review=review,
    )


def append(path: Path, record: Record) -> None:
    line = json.dumps(asdict(record), ensure_ascii=False).encode() + b"\n"
    with path.open("ab+") as handle:
        if handle.tell() > 0:
            handle.seek(-1, 2)
            line = line if handle.read() == b"\n" else b"\n" + line
        handle.write(line)


def read(path: Path) -> Log:
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    parsed = [(number, parse(line)) for number, line in enumerate(text.split("\n"), 1) if line.strip()]
    return Log(
        tuple(record for _number, record in parsed if record is not None),
        tuple(number for number, record in parsed if record is None),
    )


def shown(count: int | None) -> str:
    return MISSING if count is None else f"{count:,}"


def dollars(cost: float | None) -> str:
    return MISSING if cost is None else f"{cost:.4f} USD"


def section(title: str, lines: Sequence[str]) -> list[str]:
    return [title, *(f"    {line}" for line in lines)] if lines else []


def render(record: Record) -> str:
    lines = [f"{'合格' if record.ok else '不合格'}: {record.name}"]
    if record.stopped_at is not None:
        lines.extend((f"止まった場所: {record.stopped_at}", f"理由: {record.reason}"))
    lines.extend(section(f"落ちた検査: {', '.join(record.failed_checks)}", record.details))
    span = f"{record.start_commit[:SHORT] or 'なし'}..{record.end_commit[:SHORT] or 'なし'}"
    lines.extend(section(f"変更したファイル: {len(record.changed)}件({span})", record.changed))
    if not record.changed:
        lines.append(f"変更したファイル: 0件({span})")
    if record.branch:
        lines.append(
            f"作業ブランチ: {record.branch}(確かめる: git log -p {record.start_commit[:SHORT]}..{record.branch}、"
            f"消す: git branch -D {record.branch})"
        )
    lines.extend(section("用語集の変更(暫定承認。人が確かめる):", record.glossary))
    lines.extend(section(f"未解決の記録(人が確かめる): {len(record.unresolved)}件", record.unresolved))
    lines.extend(section("別のモデルのレビュー(指摘と返答):", record.review))
    lines.extend(section("注意:", record.warnings))
    lines.append(
        f"費用: {dollars(record.cost_usd)}、トークン: {shown(record.tokens)}、ターン: {shown(record.turns)}、"
        f"所要時間: {record.seconds:.1f} 秒"
    )
    lines.extend(section("エージェントの最後の報告(合否には使っていない):", record.said.splitlines()))
    return "\n".join(lines)


def counts(names: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(names).items(), key=lambda pair: (-pair[1], pair[0])))


def local(at: str) -> str:
    found = moment(at)
    return at if found is None else found.astimezone().strftime("%Y-%m-%d %H:%M")


def aggregate(log: Log, since: datetime.datetime, until: datetime.datetime) -> Summary:
    dated = [(moment(record.at), record) for record in log.records]
    kept = [record for at, record in dated if at is not None and since <= at <= until]
    failed = [record for record in kept if not record.ok]
    costs = [record.cost_usd for record in kept if record.cost_usd is not None]
    tokens = [record.tokens for record in kept if record.tokens is not None]
    seconds = sum(record.seconds for record in kept)
    return Summary(
        since=since.isoformat(timespec="seconds"),
        until=until.isoformat(timespec="seconds"),
        total=len(kept),
        passed=len(kept) - len(failed),
        failed=len(failed),
        pass_rate=(len(kept) - len(failed)) / len(kept) if kept else None,
        stopped_at=counts(record.stopped_at or MISSING for record in failed),
        failed_checks=counts(name for record in failed for name in record.failed_checks),
        cost_usd=round(sum(costs), 6),
        cost_unknown=len(kept) - len(costs),
        tokens=sum(tokens),
        tokens_unknown=len(kept) - len(tokens),
        seconds=round(seconds, 2),
        average_seconds=round(seconds / len(kept), 2) if kept else None,
        failures=tuple(
            {"at": record.at, "name": record.name, "stopped_at": record.stopped_at or MISSING, "reason": record.reason}
            for record in failed
        ),
        broken_lines=log.broken,
    )


def tallied(found: dict[str, int]) -> str:
    return "、".join(f"{name} {count}件" for name, count in found.items()) or "なし"


def besides(unknown: int) -> str:
    return f"(ほかに、{MISSING}の回が {unknown}件)" if unknown else ""


def render_summary(summary: Summary) -> str:
    rate = "-" if summary.pass_rate is None else f"{summary.pass_rate:.1%}"
    average = "-" if summary.average_seconds is None else f"{summary.average_seconds:.1f} 秒"
    lines = [
        f"対象期間: {local(summary.since)} から {local(summary.until)} まで",
        f"実行: {summary.total}件、合格: {summary.passed}件、不合格: {summary.failed}件、合格率: {rate}",
        f"止まった場所: {tallied(summary.stopped_at)}",
        f"落ちた検査: {tallied(summary.failed_checks)}",
        f"費用の合計: {dollars(summary.cost_usd)}{besides(summary.cost_unknown)}",
        f"トークンの合計: {shown(summary.tokens)}{besides(summary.tokens_unknown)}",
        f"所要時間: 合計 {summary.seconds:.1f} 秒、平均 {average}",
    ]
    failures = [
        f"{local(found['at'])} {found['name']} [{found['stopped_at']}] {found['reason']}" for found in summary.failures
    ]
    lines.extend(section("失敗した回:", failures))
    if summary.broken_lines:
        numbers = "、".join(str(number) for number in summary.broken_lines)
        lines.append(
            f"警告: 読めない行が {len(summary.broken_lines)}件ある({numbers}行目)。集計に入っていない。{BROKEN_FIX}"
        )
    return "\n".join(lines)
