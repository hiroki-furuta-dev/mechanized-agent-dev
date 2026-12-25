import os
from pathlib import Path

from mechanized_agent_dev import parts
from mechanized_agent_dev.model import Part


def test_one_part_is_the_whole_list(tmp_path: Path) -> None:
    names = ("a", "b", "c")
    assert parts.mine(names, Part(0, 1, tmp_path)) == names


def test_the_largest_part_is_rounded_up() -> None:
    assert parts.largest(("a", "b", "c", "d"), 3) == 2
    assert parts.largest(("a", "b", "c"), 3) == 1
    assert parts.largest((), 3) == 0


def test_this_one_fails_only_in_ci() -> None:
    assert "GITHUB_ACTIONS" not in os.environ
