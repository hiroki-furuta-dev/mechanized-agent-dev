import json
import re
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import boundary, tools
from mechanized_agent_dev.model import Context, Part, Result

NAME = "parts"
MOST = 20
SHAPE = re.compile(r"(\d{1,2})/(\d{1,2})")
COLLECTED = re.compile(r"^(\d+) tests? collected", re.MULTILINE)
NO_TESTS = 5
SHOWN = 5
FIX = (
    "直し方: 分けた検査を、同じ commit と同じ数で、0 番から最後の番まで全部流し、--share に渡した場所のファイルを"
    "全部そろえてから、--join で流す。テストの名前が実行のたびに変わるなら、変わらない名前にする"
)


@dataclass(frozen=True)
class Record:
    tests: tuple[str, ...]
    passed: int
    seconds: float
    spent: dict[str, float]


def parse(text: str, share: Path, joining: bool) -> Part | None:
    found = SHAPE.fullmatch(text)
    if found is None:
        return None
    index, total = int(found.group(1)), int(found.group(2))
    return Part(index, total, share, joining) if index < total <= MOST else None


def everything(root: Path) -> tuple[str, ...] | None:
    proc = tools.pytest(root, "--collect-only")
    if proc.returncode == NO_TESTS:
        return ()
    names = sorted(tools.NODE.findall(proc.stdout))
    counted = COLLECTED.search(proc.stdout)
    whole = counted is not None and int(counted.group(1)) == len(names) == len(set(names))
    return tuple(names) if proc.returncode == 0 and whole else None


def mine(names: tuple[str, ...], part: Part) -> tuple[str, ...]:
    return names[part.index :: part.total]


def largest(names: tuple[str, ...], total: int) -> int:
    whole, rest = divmod(len(names), total)
    return whole + 1 if rest else whole


def path_of(part: Part, index: int) -> Path:
    return part.share / f"part-{index}-of-{part.total}.json"


def save(part: Part, record: Record) -> None:
    part.share.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        {"tests": record.tests, "passed": record.passed, "seconds": record.seconds, "spent": record.spent},
        ensure_ascii=False,
    )
    path_of(part, part.index).write_text(text, encoding="utf-8")


def load(path: Path) -> Record | None:
    try:
        table = boundary.table(boundary.json_value(path.read_text(encoding="utf-8"))) or {}
    except (OSError, ValueError):
        return None
    tests, spent = boundary.strings(table.get("tests")), boundary.table(table.get("spent"))
    passed, seconds = table.get("passed"), table.get("seconds")
    if tests is None or spent is None or not isinstance(passed, int) or not isinstance(seconds, int | float):
        return None
    return Record(
        tests, passed, float(seconds), {name: float(value) for name, value in spent.items() if isinstance(value, float)}
    )


def shown(label: str, names: list[str]) -> tuple[str, ...]:
    if not names:
        return ()
    rest = f" ほか {len(names) - SHOWN} 件" if len(names) > SHOWN else ""
    return (f"{label} {len(names)} 件: {'、'.join(names[:SHOWN])}{rest}",)


def differences(expected: tuple[str, ...], records: list[Record]) -> tuple[str, ...]:
    ran = [name for record in records for name in record.tests]
    seen = set(ran)
    return (
        *shown("どの分でも流していないテスト", [name for name in expected if name not in seen]),
        *shown("2回以上流したテスト", sorted({name for name in seen if ran.count(name) > 1})),
        *shown("一覧に無いテスト", sorted(seen - set(expected))),
    )


def together(records: list[Record]) -> tuple[float, dict[str, float]]:
    spent = dict[str, float]()
    for record in records:
        for name, taken in record.spent.items():
            spent[name] = spent.get(name, 0.0) + taken
    return sum(record.seconds for record in records), spent


def compared(context: Context, part: Part) -> tuple[Result, list[Record]]:
    loaded = {index: load(path_of(part, index)) for index in range(part.total)}
    records = [record for record in loaded.values() if record is not None]
    absent = [str(index) for index, record in loaded.items() if record is None]
    if absent:
        message = f"分けた検査の記録が無いか、読めない: {part.total} 個のうち {'、'.join(absent)} 番"
        return Result(NAME, False, 0, (message, FIX)), []
    expected = everything(context.root)
    if expected is None:
        return Result(NAME, False, 0, ("テストの一覧を集められなかった", FIX)), []
    problems = differences(expected, records)
    if problems:
        return Result(NAME, False, len(expected), (*problems, FIX)), []
    if sum(record.passed for record in records) == 0:
        return Result(NAME, False, 0, ("合格したテストが、全部の分を合わせて0件だった", FIX)), []
    return Result(NAME, True, len(expected)), records
