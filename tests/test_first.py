from lab import manual
from lab import repo as lab
from mechanized_agent_dev.checks import python_test_first
from tests.test_entry import report

IMPORTS = """\
from __future__ import annotations

import os.path as p, no_such_module
from calc import add, double as twice
from calc import *
from . import near

LIMIT = 1
"""


def test_each_imported_name_is_guarded_and_the_rest_is_kept() -> None:
    lines = python_test_first.tolerant(IMPORTS).splitlines()
    assert lines[0] == "from __future__ import annotations"
    assert lines.index(f"class {python_test_first.HOLDER}:") < lines.index("try:")
    assert [line.strip() for line in lines if python_test_first.HOLDER + "(" in line] == [
        "p = MadMissingName('os.path')",
        "no_such_module = MadMissingName('no_such_module')",
        "add = MadMissingName('add')",
        "twice = MadMissingName('double')",
        "near = MadMissingName('near')",
    ]
    assert [line for line in lines if line.startswith("from ")][1:] == ["from calc import *"]
    assert lines.count("except ImportError:") == 5 and lines[-1] == "LIMIT = 1"


def test_a_file_without_imports_or_with_a_syntax_error_is_left_as_it_is() -> None:
    assert python_test_first.tolerant("LIMIT = 1\n") == "LIMIT = 1\n"
    assert python_test_first.tolerant("from __future__ import annotations\nfrom calc import *\n").count("try:") == 0
    assert python_test_first.tolerant("def broken(:\n") == "def broken(:\n"


def test_an_old_behaviour_test_is_named_even_behind_a_new_import(bare: lab.Repo) -> None:
    bare.write("calc.py", manual.DOUBLED_MODULE)
    bare.write("tests/test_calc.py", manual.MIXED_TEST)
    code, data = report(bare)
    found = data.checks["test-first"]
    assert (code, found.ok) == (1, False)
    assert [line for line in found.messages if "test_add_again" in line]
    assert not [line for line in found.messages if "test_double" in line]


def test_a_test_of_a_new_function_passes_the_check(bare: lab.Repo) -> None:
    bare.write("calc.py", manual.DOUBLED_MODULE)
    bare.write("tests/test_calc.py", manual.DOUBLED_TEST)
    code, data = report(bare)
    assert (code, data.checks["test-first"].ok) == (0, True)
