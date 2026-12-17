import json
from importlib import resources

HOOK_CONFIG_FILE = ".pre-commit-config.yaml"
WORKFLOW_FILE = ".github/workflows/check.yml"
WORKFLOW_SOURCE = "workflow.yml"
SETTINGS_FILE = ".claude/settings.json"
INSTRUCTION_FILE = "AGENTS.md"
IGNORE_FILE = ".gitignore"
REPOSITORY = "hiroki-furuta-dev/mechanized-agent-dev"
PLUGIN = "mechanized-agent-dev@mechanized-agent-dev"

HOOK_CONFIG = """\
repos:
  - repo: local
    hooks:
      - id: mad-check
        name: mad check
        entry: uv run mad check --staged
        language: system
        pass_filenames: false
        always_run: true
        verbose: true
"""

AGENT_SETTINGS: dict[str, object] = {"autoCompactWindow": 500000, "idleCompaction": False}

INSTRUCTIONS = """\
目的: (このリポジトリで作るものを1文で書く)
検査: `uv run mad check`
範囲: 頼まれた作業の範囲の外は変えない。範囲の外で見つけたことは報告に書く。
誤りの記録: 指摘された誤りと、自分で見つけた誤りは `uv run mad ledger add <類型> <起きたことを1文で>` で台帳に足す。
"""

IGNORE = """\
.venv/
__pycache__/
.pytest_cache/
"""

PYTEST_TABLE = """\
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src", "."]
"""


def table_for_tests(places: tuple[str, ...]) -> str:
    if not places:
        return PYTEST_TABLE
    tests = ", ".join(json.dumps(f"{place}tests") for place in places)
    paths = ", ".join(json.dumps(place.rstrip("/")) for place in places)
    return f"[tool.pytest.ini_options]\ntestpaths = [{tests}]\npythonpath = [{paths}]\n"


MAD_TABLE = """\
[tool.mad]
language = "python"
protected = ["uv.lock", ".pre-commit-config.yaml", ".github/", "AGENTS.md", ".claude/"]
"""


def settings_text(table: dict[str, object]) -> str:
    return json.dumps(table, indent=2, ensure_ascii=False) + "\n"


def workflow() -> str:
    return resources.files("mechanized_agent_dev").joinpath(WORKFLOW_SOURCE).read_text(encoding="utf-8")
