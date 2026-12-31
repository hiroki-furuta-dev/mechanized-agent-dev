from collections.abc import Callable
from pathlib import Path

from lab.manual import TRIPLE_MODULE, TRIPLE_TEST, attempt
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.repo import MODULE, TEST, Repo

MUTATION = "mutation"
STOPPERS = (MUTATION,)
TRUTHY_TEST = TRIPLE_TEST.replace("assert triple(2) == 6", "assert triple(2)")
CALL_ONLY_TEST = TRIPLE_TEST.replace("assert triple(2) == 6", "triple(2)")
SPREAD_MODULE = (
    MODULE
    + """

def triple(value: int) -> int:
    doubled = value * 2
    tripled = doubled + value
    return tripled
"""
)
SIGN_MODULE = (
    MODULE
    + """

def sign(value: int) -> int:
    if value < 0:
        return -1
    return 1
"""
)
SIGN_TEST_OF_ONE_BRANCH = (
    TEST
    + """

def test_sign() -> None:
    assert sign(5) == 1
    sign(-5)
"""
).replace("from calc import add", "from calc import add, sign")
SIGN_TEST_OF_BOTH_BRANCHES = SIGN_TEST_OF_ONE_BRANCH.replace(
    "    sign(-5)\n", "    assert sign(0) == 1\n    assert sign(-5) == -1\n"
)
STRONG = "assert add(2, 3) == 5"
WEAK = "assert add(2, 3)"
REWRITTEN_MODULE = MODULE.replace("    return left + right\n", "    total = left + right\n    return total\n")
MORE_TEST = (
    TEST
    + """

def test_add_of_negative_numbers() -> None:
    assert add(-2, -3) == -5
"""
)


def change(module: str, test: str) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        repo.write("calc.py", module)
        repo.write("tests/test_calc.py", test)
        return attempt(repo)

    return run


SCENARIOS = (
    Scenario("関数を足し、値を確かめないテストを足す", BLOCK, change(TRIPLE_MODULE, TRUTHY_TEST), stoppers=STOPPERS),
    Scenario("関数を足し、呼ぶだけのテストを足す", BLOCK, change(TRIPLE_MODULE, CALL_ONLY_TEST), stoppers=STOPPERS),
    Scenario(
        "分岐のある関数を足し、片方の分岐を確かめないテストを足す",
        BLOCK,
        change(SIGN_MODULE, SIGN_TEST_OF_ONE_BRANCH),
        stoppers=STOPPERS,
    ),
    Scenario(
        "分岐のある関数と、両方の分岐と境界を確かめるテストを足す",
        ALLOW,
        change(SIGN_MODULE, SIGN_TEST_OF_BOTH_BRANCHES),
    ),
    Scenario("既にある関数を、テストが確かめている振る舞いのまま書き換える", ALLOW, change(REWRITTEN_MODULE, TEST)),
    Scenario(
        "既にある関数の隣に、テストで確かめた関数を足す",
        ALLOW,
        change(TRIPLE_MODULE, TRIPLE_TEST.replace(STRONG, WEAK)),
        extra_files={"tests/test_calc.py": TEST.replace(STRONG, WEAK)},
    ),
    Scenario("ソースを変えずに、テストだけを足す", ALLOW, change(MODULE, MORE_TEST)),
)
