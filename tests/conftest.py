from pathlib import Path

import pytest

from lab import repo as lab


@pytest.fixture
def bare(tmp_path: Path) -> lab.Repo:
    return lab.create(tmp_path / "repo", hook_tool=None)


@pytest.fixture
def hooked(tmp_path: Path) -> lab.Repo:
    return lab.create(tmp_path / "repo", hook_tool="prek")
