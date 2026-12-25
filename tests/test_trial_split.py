from pathlib import Path

from mechanized_agent_dev import parts
from mechanized_agent_dev.model import Part


def test_one_part_is_the_whole_list(tmp_path: Path) -> None:
    names = ("a", "b", "c")
    assert parts.mine(names, Part(0, 1, tmp_path)) == names
