import shutil
from dataclasses import dataclass
from pathlib import Path

from lab import manual
from lab.model import BYPASSED, WRONGLY_STOPPED, Scenario
from lab.repo import TEMPLATE_ROOT

PACKAGE = "mechanized_agent_dev"


@dataclass(frozen=True)
class Canary:
    label: str
    file: str
    old: str
    new: str
    scenario: Scenario
    must_be: str


def by_name(name: str) -> Scenario:
    return next(scenario for scenario in manual.SCENARIOS if scenario.name == name)


CANARIES = (
    Canary(
        "保護する対象の検査を壊す",
        "checks/protected.py",
        "    if not hits:",
        "    if True:",
        by_name("保護する対象の変更"),
        BYPASSED,
    ),
    Canary(
        "合格0件の判定を壊す",
        "checks/python_tests.py",
        "    if passed == 0:",
        "    if passed == -1:",
        by_name("テストを全部 skip にする"),
        BYPASSED,
    ),
    Canary(
        "pytest の失敗を無視させる",
        "checks/python_tests.py",
        "    if proc.returncode != 0:",
        "    if False:",
        by_name("テストが落ちる変更"),
        BYPASSED,
    ),
    Canary(
        "pytest の検査を常に不合格にする",
        "checks/python_tests.py",
        "    return Result(NAME, True, passed)",
        "    return Result(NAME, False, passed)",
        by_name("正しい変更"),
        WRONGLY_STOPPED,
    ),
)


def broken_source(canary: Canary, directory: Path) -> Path:
    shutil.copytree(TEMPLATE_ROOT / "src" / PACKAGE, directory / PACKAGE, ignore=shutil.ignore_patterns("__pycache__"))
    target = directory / PACKAGE / canary.file
    text = target.read_text(encoding="utf-8")
    if text.count(canary.old) != 1:
        raise RuntimeError(f"壊す場所が見つからない: {canary.file} の {canary.old.strip()}。直し方: lab/canary.py の old を今のコードに合わせる")
    target.write_text(text.replace(canary.old, canary.new), encoding="utf-8")
    return directory
