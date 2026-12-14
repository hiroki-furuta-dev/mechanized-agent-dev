from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from mechanized_agent_dev.model import Check

KINDS: dict[str, str] = {
    "format": "書式",
    "lint": "lint",
    "types": "型かコンパイル",
    "comments": "コメントの検出",
    "tests": "テストの実行",
    "test-settings": "テストの実行の設定の変更",
    "test-strength": "テストを弱める変更",
    "test-first": "先に落ちるテスト",
    "mutation": "コードを変えるとテストが落ちるか",
}
HOW_TO_FILL = (
    "直し方: 言語の一式(Kit)の slots に、検査の種類("
    + "、".join(KINDS)
    + ")を1つずつ書く。作った検査は kit.has(種類, 検査の名前, 関数)、作れない検査は kit.lacks(種類, 理由) で書く"
)


@dataclass(frozen=True)
class Slot:
    kind: str
    name: str | None = None
    run: Check | None = None
    absent: str = ""
    fast: bool = False


@dataclass(frozen=True)
class Kit:
    language: str
    suffixes: frozenset[str]
    slots: tuple[Slot, ...]

    def checks(self) -> dict[str, Check]:
        return {slot.name: slot.run for slot in self.slots if slot.name is not None and slot.run is not None}

    def fast(self) -> frozenset[str]:
        return frozenset(slot.name for slot in self.slots if slot.fast and slot.name is not None)


def has(kind: str, name: str, run: Check, fast: bool = False) -> Slot:
    return Slot(kind, name, run, fast=fast)


def lacks(kind: str, why: str) -> Slot:
    return Slot(kind, absent=why)


def slot_problem(slot: Slot) -> str | None:
    present = slot.name is not None and slot.run is not None
    if slot.kind not in KINDS:
        return f"知らない種類: {slot.kind}"
    if present and slot.absent:
        return f"{slot.kind}: 検査と「無い」理由の両方がある"
    if not present and (slot.name is not None or slot.run is not None):
        return f"{slot.kind}: 検査の名前と関数の片方しか無い"
    if not present and not slot.absent.strip():
        return f"{slot.kind}: 検査が無いのに、無い理由が書かれていない"
    if not present and slot.fast:
        return f"{slot.kind}: 無い検査に、速い検査の印が付いている"
    return None


def problems(kit: Kit) -> tuple[str, ...]:
    found = [problem for problem in map(slot_problem, kit.slots) if problem is not None]
    kinds = [slot.kind for slot in kit.slots]
    found.extend(f"{kind}: この種類が書かれていない" for kind in KINDS if kind not in kinds)
    found.extend(f"{kind}: この種類が2回書かれている" for kind in KINDS if kinds.count(kind) > 1)
    names = [slot.name for slot in kit.slots if slot.name is not None]
    found.extend(f"{name}: 検査の名前が2回使われている" for name in sorted(set(names)) if names.count(name) > 1)
    if not kit.suffixes:
        found.append("suffixes: この言語のソースの拡張子が1つも書かれていない")
    found.extend(
        f"suffixes: 拡張子は . で始まる小文字で書く: {suffix}"
        for suffix in sorted(kit.suffixes)
        if not suffix.startswith(".") or len(suffix) < 2 or suffix != suffix.lower()
    )
    return tuple(f"{kit.language} の一式の {problem}" for problem in found)


def clashes(kits: Mapping[str, Kit], common: Iterable[str]) -> tuple[str, ...]:
    found: list[str] = []
    names = dict.fromkeys(common, "共通の検査")
    suffixes = dict[str, str]()
    for language, kit in kits.items():
        if kit.language != language:
            found.append(f"{language} として登録した一式の language が {kit.language} になっている")
        for name in kit.checks():
            if name in names:
                found.append(f"検査の名前 {name} が、{names[name]}と {language} の一式で重なる")
            names.setdefault(name, f"{language} の一式")
        for suffix in sorted(kit.suffixes):
            if suffix in suffixes:
                found.append(f"拡張子 {suffix} が、{suffixes[suffix]} と {language} の一式で重なる")
            suffixes.setdefault(suffix, language)
    return tuple(found)


def table(kit: Kit) -> tuple[str, ...]:
    by_kind = {slot.kind: slot for slot in kit.slots}
    lines: list[str] = []
    for kind, label in KINDS.items():
        slot = by_kind.get(kind)
        if slot is None:
            lines.append(f"  {label}({kind}): 書かれていない")
        elif slot.name is None:
            lines.append(f"  {label}({kind}): 無い({slot.absent})")
        else:
            lines.append(f"  {label}({kind}): {slot.name}" + ("(編集のたびに実行)" if slot.fast else ""))
    return tuple(lines)
