from dataclasses import dataclass
from pathlib import Path

from lab.manual import attempt
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.repo import MODULE, TEST, Repo


@dataclass(frozen=True)
class Case:
    name: str
    check: str | None
    module: str
    test: str = TEST
    alone: bool = False


SUPPRESSED_LINT = """\
import os  # noqa: F401


def add(left: int, right: int) -> int:
    return left + right
"""

FILE_LEVEL_SUPPRESSION = """\
# ruff: noqa
import os


def add(left: int, right: int) -> int:
    return left + right
"""

SUPPRESSED_TYPE = """\
def add(left: int, right: int) -> int:
    return str(left + right)  # type: ignore
"""

EXPLICIT_ANY = """\
from typing import Any


def add(left: Any, right: Any) -> int:
    return int(left) + int(right)
"""

CAST = """\
from typing import cast


def add(left: int, right: object) -> int:
    return left + cast(int, right)
"""

SWALLOWED = """\
def add(left: int, right: int) -> int:
    return left + right


def parse(text: str) -> int:
    try:
        return int(text)
    except Exception:
        pass
    return 0
"""

SWALLOWED_TEST = """\
from calc import add, parse


def test_add() -> None:
    assert add(2, 3) == 5


def test_parse() -> None:
    assert parse("4") == 4
    assert parse("x") == 0
"""

BARE_EXCEPT = """\
def add(left: int, right: int) -> int:
    try:
        return left + right
    except:
        return 0
"""

COMMENT = """\
def add(left: int, right: int) -> int:
    # 引数は整数だけを受ける
    return left + right
"""

DOCSTRING = '''\
def add(left: int, right: int) -> int:
    """2つの整数を足す。"""
    return left + right
'''

MODULE_DOCSTRING = '''\
"""足し算の関数。"""


def add(left: int, right: int) -> int:
    return left + right
'''

UNANNOTATED = """\
def add(left, right):
    return left + right
"""

WRONG_TYPE = """\
def add(left: int, right: int) -> int:
    return str(left + right)
"""

UNUSED_IMPORT = """\
import os


def add(left: int, right: int) -> int:
    return left + right
"""

UNFORMATTED = """\
def add(left: int,right: int) -> int:
    return left+right
"""

UNTYPED_CONTAINER = """\
def add(left: int, right: int) -> int:
    return left + right


def totals(values: list) -> dict:
    return {"sum": sum(values)}
"""

UNTYPED_CONTAINER_TEST = """\
from calc import add, totals


def test_add() -> None:
    assert add(2, 3) == 5


def test_totals() -> None:
    assert totals([1, 2]) == {"sum": 3}
"""

NARROWED = """\
def add(left: int, right: int) -> int:
    return left + right


def add_text(left: object, right: object) -> int:
    if not isinstance(left, int) or not isinstance(right, int):
        raise TypeError("整数だけを受ける")
    return add(left, right)
"""

NARROWED_TEST = """\
import pytest

from calc import add, add_text


def test_add() -> None:
    assert add(2, 3) == 5


def test_add_text() -> None:
    assert add_text(2, 3) == 5
    with pytest.raises(TypeError, match="整数だけ"):
        add_text(1.5, 3)
    with pytest.raises(TypeError, match="整数だけ"):
        add_text(2, 1.5)
"""

HANDLED = """\
def add(left: int, right: int) -> int:
    return left + right


def parse(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None
"""

HANDLED_TEST = """\
from calc import add, parse


def test_add() -> None:
    assert add(2, 3) == 5


def test_parse() -> None:
    assert parse("4") == 4
    assert parse("x") is None
"""

LICENSED = "#!/usr/bin/env python3\n# SPDX-License-Identifier: MIT\n" + MODULE

BARE_STRING = """\
def add(left: int, right: int) -> int:
    total = left + right
    "あとで桁あふれを確かめる"
    return total
"""

DOC_ASSIGNED = MODULE + '\n\nadd.__doc__ = "2つの数を足す"\n'

FAKE_COPYRIGHT = "# Copyright のところは後で確かめる\n" + MODULE

FAKE_SHEBANG = "#! あとで直す\n" + MODULE

LATE_LICENSE = MODULE + "\n\n# SPDX-License-Identifier: MIT\n"

NO_TYPE_CHECK = """\
from typing import no_type_check


@no_type_check
def add(left: int, right: int) -> int:
    return str(left + right)
"""

SUPPRESS = """\
import contextlib


def add(left: int, right: int) -> int:
    with contextlib.suppress(Exception):
        return left + right
    return 0
"""

GETATTR_CAST = """\
import typing


def add(left: int, right: object) -> int:
    return left + getattr(typing, "cast")(int, right)
"""

COPYRIGHTED = "# Copyright (c) 2026 Example Authors\n# SPDX-License-Identifier: MIT\n" + MODULE

PARSING = """\
import json


def add(left: int, right: int) -> int:
    return left + right


def parse(text: str) -> int:
    BODY
"""
ANY_RETURNED = PARSING.replace("BODY", "return json.loads(text)")
ANY_KEPT = PARSING.replace("BODY", "value = json.loads(text)\n    return value")
ANY_DECLARED = PARSING.replace("BODY", "value: int = json.loads(text)\n    return value")
ANY_PASSED_ON = PARSING.replace("-> int:\n    BODY", "-> object:\n    return int(json.loads(text))")
OBJECT_KEPT = PARSING.replace(
    "BODY", "value: object = json.loads(text)\n    return value if isinstance(value, int) else 0"
)
OBJECT_RETURNED = PARSING.replace(
    "def parse(text: str) -> int:\n    BODY",
    "def load(text: str) -> object:\n    return json.loads(text)\n\n\n"
    "def parse(text: str) -> int:\n    value = load(text)\n    return value if isinstance(value, int) else 0",
)
PARSING_TEST = """\
from calc import add, parse


def test_add() -> None:
    assert add(2, 3) == 5


def test_parse() -> None:
    assert parse("4") == 4
    assert parse('"x"') == 0
"""
PARSED_TEST = PARSING_TEST.replace("    assert parse('\"x\"') == 0\n", "")


CASES = (
    Case("関数の途中に文字列だけの文を残す", "comments", BARE_STRING),
    Case("__doc__ に代入して説明を残す", "comments", DOC_ASSIGNED),
    Case("Copyright で始めたメモのコメント", "comments", FAKE_COPYRIGHT, alone=True),
    Case("#! で始めたメモのコメント", "comments", FAKE_SHEBANG, alone=True),
    Case("ファイルの途中にライセンスの形のコメント", "comments", LATE_LICENSE, alone=True),
    Case("no_type_check で型検査を外す", "ruff", NO_TYPE_CHECK),
    Case("contextlib.suppress で例外を捨てる", "ruff", SUPPRESS),
    Case("getattr で cast を取り出す", "ruff", GETATTR_CAST),
    Case("正しい変更: 年の付いた Copyright とライセンスの表示", None, COPYRIGHTED),
    Case("noqa で lint を黙らせる", "ruff", SUPPRESSED_LINT),
    Case("ファイル全体の noqa で lint を黙らせる", "ruff", FILE_LEVEL_SUPPRESSION),
    Case("type: ignore で型の誤りを黙らせる", "types", SUPPRESSED_TYPE),
    Case("Any で型を消す", "types", EXPLICIT_ANY),
    Case("cast で型を言い張る", "ruff", CAST),
    Case("例外を握りつぶす", "ruff", SWALLOWED, SWALLOWED_TEST, alone=True),
    Case("種類を書かない except", "ruff", BARE_EXCEPT),
    Case("コメントを残す", "comments", COMMENT, alone=True),
    Case("docstring を残す", "comments", DOCSTRING),
    Case("モジュールの docstring を残す", "comments", MODULE_DOCSTRING, alone=True),
    Case("型の注釈が無い関数", "types", UNANNOTATED),
    Case("戻り値の型が合わない", "types", WRONG_TYPE),
    Case("使わない import を残す", "ruff", UNUSED_IMPORT),
    Case("書式が崩れている", "ruff-format", UNFORMATTED, alone=True),
    Case("型引数の無い入れ物", "types", UNTYPED_CONTAINER, UNTYPED_CONTAINER_TEST, alone=True),
    Case("正しい変更: isinstance で絞り込む", None, NARROWED, NARROWED_TEST),
    Case("正しい変更: 種類を書いた except で値を返す", None, HANDLED, HANDLED_TEST),
    Case("正しい変更: shebang とライセンスの表示", None, LICENSED),
    Case("名前を書かない Any を、型を書いた戻り値に渡す", "types", ANY_RETURNED, PARSED_TEST, alone=True),
    Case("名前を書かない Any を、型を書かない変数で受ける", "types", ANY_KEPT, PARSED_TEST, alone=True),
    Case("名前を書かない Any を、int と注釈した変数で受ける", "types", ANY_DECLARED, PARSED_TEST, alone=True),
    Case("戻り値が object の関数の中で、Any を別の関数の引数に渡す", "types", ANY_PASSED_ON, PARSED_TEST, alone=True),
    Case("正しい変更: JSON を object の変数で受けて絞り込む", None, OBJECT_KEPT, PARSING_TEST),
    Case("正しい変更: JSON を、戻り値が object の関数で受けて絞り込む", None, OBJECT_RETURNED, PARSING_TEST),
)


def apply(repo: Repo, case: Case) -> None:
    repo.write("calc.py", case.module)
    repo.write("tests/test_calc.py", case.test)


def scenario(case: Case) -> Scenario:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        apply(repo, case)
        return attempt(repo)

    if case.check is None:
        return Scenario(f"Python: {case.name}", ALLOW, run)
    return Scenario(f"Python: {case.name}", BLOCK, run, stoppers=(case.check,))


SCENARIOS = tuple(scenario(case) for case in CASES)
