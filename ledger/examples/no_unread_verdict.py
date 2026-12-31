from pathlib import Path

from lab.model import Outcome
from lab.repo import Repo
from lab.review import FOUND, REVIEW, reviewer, told


def unchanged(repo: Repo, _transcript: Path | None) -> Outcome:
    proc = repo.mad("review", extra_env=reviewer(repo, FOUND))
    asked = told(repo, "asked.jsonl")
    return Outcome(REVIEW if proc.returncode or asked else None, f"{proc.stdout}{proc.stderr}{asked}")
