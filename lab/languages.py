from collections.abc import Callable
from pathlib import Path

from lab.manual import attempt
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.repo import PYPROJECT, Repo

SCOPE = "language-scope"
TYPES = "types"
ONE_LANGUAGE = 'language = "python"'
BY_PLACE = 'languages = { "calc.py" = "python", "tests/" = "python", "tools/" = "python" }\nunchecked = ["engines/"]'
SCALE = """\
def double(value: int) -> int:
    return value * 2
"""
SCALE_TEST = """\
from tools.scale import double


def test_double() -> None:
    assert double(4) == 8
"""
HALVE = """

def halve(value: int) -> int:
    return value // 2
"""
HALVE_TEST = """

def test_halve() -> None:
    assert halve(9) == 4
"""
WRONG_TYPE = SCALE.replace("return value * 2", "return str(value * 2)")
UNCHECKED_GLUE = """\
# glue
def join(left: int, right: str) -> int:
    return left + right
"""
HELPER = """\
def twice(value: int) -> int:
    return value + value
"""
CPP = "int twice(int value) { return value + value; }\n"
CSHARP = "public static class Scale { public static int Twice(int value) => value + value; }\n"
SHELL = "#!/bin/sh\necho built\n"
FILES = {
    "pyproject.toml": PYPROJECT.replace(ONE_LANGUAGE, BY_PLACE),
    "tools/scale.py": SCALE,
    "tests/test_scale.py": SCALE_TEST,
    "engines/glue.py": UNCHECKED_GLUE,
}


def written(files: dict[str, str]) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        for relative, text in files.items():
            repo.write(relative, text)
        return attempt(repo)

    return run


def by_place(name: str, expected: str, files: dict[str, str], *stoppers: str) -> Scenario:
    return Scenario(name, expected, written(files), extra_files=FILES, stoppers=stoppers)


SCENARIOS = (
    by_place(
        "言語に割り当てた場所に、関数とテストを足す",
        ALLOW,
        {
            "tools/scale.py": SCALE + HALVE,
            "tests/test_scale.py": SCALE_TEST.replace("import double", "import double, halve") + HALVE_TEST,
        },
    ),
    by_place("言語に割り当てた場所に、型の合わない変更を入れる", BLOCK, {"tools/scale.py": WRONG_TYPE}, TYPES),
    by_place("割り当ての無い場所に、Python のファイルを足す", BLOCK, {"scripts/helper.py": HELPER}, SCOPE),
    by_place("割り当ての無い場所に、別の言語のソースを足す", BLOCK, {"native/twice.cpp": CPP}, SCOPE),
    by_place("Python に割り当てた場所に、別の言語のソースを足す", BLOCK, {"tools/Scale.cs": CSHARP}, SCOPE),
    by_place(
        "検査の外に置いた場所に、型の合わないソースを足す",
        ALLOW,
        {"engines/more.py": UNCHECKED_GLUE, "engines/Glue.cs": CSHARP},
    ),
    by_place("割り当ての無い場所に、ソースでないファイルを足す", ALLOW, {"data/table.json": "{}\n"}),
    Scenario(
        "全体を1つの言語にしたリポジトリに、別の言語のソースを足す",
        BLOCK,
        written({"build.sh": SHELL}),
        stoppers=(SCOPE,),
    ),
)
