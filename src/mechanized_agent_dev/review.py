import json
import os
import shlex
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import agents, boundary, gitio, stop, tools
from mechanized_agent_dev.checks import ledger
from mechanized_agent_dev.model import ConfigError, ReviewSettings

COMMAND_VARIABLE = "MAD_REVIEW_COMMAND"
UNCHANGED = "変更なし"
TOLD_LIMIT = 300
NOT_CHECKED = "(検査の結果は渡していない。書式、lint、型、テストの合否は、別の検査が見ている)\n"
CODEX = (
    "codex",
    "exec",
    "--json",
    "--sandbox",
    "read-only",
    "--ephemeral",
    "--ignore-user-config",
    "--skip-git-repo-check",
    "--disable",
    "shell_tool",
    "--disable",
    "unified_exec",
    "-",
)
REFUSED = ("command(*)", "read_file(*)", "write_file(*)", "read_url(*)", "mcp(*)")
ANTIGRAVITY = (
    "agy",
    "--output-format",
    "json",
    "--no-server",
    "--disable-slash-commands",
    "--settings",
    json.dumps({"permissions": {"allow": [], "deny": REFUSED}}),
)


@dataclass(frozen=True)
class Reviewer:
    command: tuple[str, ...]
    answer: Callable[[str], str | None]
    apart: bool = True


@dataclass(frozen=True)
class Target:
    diff: str
    ledger: str = ""


@dataclass(frozen=True)
class Review:
    agent: str
    kind: str
    text: str = ""

    def findings(self) -> tuple[str, ...]:
        return tuple(self.text.splitlines()) if self.kind == stop.FOUND else ()

    def code(self) -> int:
        return {stop.AGREED: 0, UNCHANGED: 0, stop.FOUND: 1}.get(self.kind, 2)


def said_by(key: str, table: dict[str, object]) -> str | None:
    found = table.get(key)
    return found if isinstance(found, str) else None


def whole_table(text: str) -> dict[str, object]:
    try:
        return boundary.table(boundary.json_value(text)) or {}
    except json.JSONDecodeError:
        return {}


def claude_answer(text: str) -> str | None:
    return said_by("result", whole_table(text))


def codex_answer(text: str) -> str | None:
    rows = boundary.json_rows(text)
    if not any(row.get("type") == "turn.completed" for row in rows):
        return None
    items = [boundary.table(row.get("item")) or {} for row in rows if row.get("type") == "item.completed"]
    said = [said_by("text", item) for item in items if item.get("type") == "agent_message"]
    return said[-1] if said else None


def antigravity_answer(text: str) -> str | None:
    table = whole_table(text)
    return said_by("response", table) if table.get("status") == "SUCCESS" else None


REVIEWERS = {
    agents.CLAUDE: Reviewer(stop.DEFAULT_REVIEWER, claude_answer, apart=False),
    agents.CODEX: Reviewer(CODEX, codex_answer),
    agents.ANTIGRAVITY: Reviewer(ANTIGRAVITY, antigravity_answer),
}


def reviewer(settings: ReviewSettings, asked: str | None) -> tuple[str, Reviewer]:
    agent = asked or settings.agent
    usual = REVIEWERS[agent]
    try:
        override = tuple(shlex.split(os.environ.get(COMMAND_VARIABLE, "")))
    except ValueError as error:
        raise ConfigError(f"環境変数 {COMMAND_VARIABLE} を読めない: {error}。直し方: 引用符を閉じる") from error
    command = override or (settings.command if agent == settings.agent else ())
    return agent, Reviewer(command, usual.answer, apart=False) if command else usual


def ask(chosen: Reviewer, timeout: float, root: Path, prompt: str) -> tuple[str, str]:
    kept = {key: value for key, value in os.environ.items() if key not in tools.REPOSITORY_VARIABLES}
    environment = {**kept, stop.REVIEWER_FLAG: "1"}
    try:
        with tempfile.TemporaryDirectory(prefix="mad-review-") as empty:
            place = Path(empty) if chosen.apart else root
            proc = tools.guarded(list(chosen.command), place, environment, timeout, None, prompt)
    except subprocess.TimeoutExpired:
        return stop.FAILED, f"レビューが {timeout:g} 秒で終わらなかった"
    except OSError as error:
        return stop.FAILED, f"レビューを起動できなかった: {error}"
    answer = chosen.answer(proc.stdout)
    if proc.returncode != 0 or answer is None or not answer.strip():
        told = " ".join((proc.stderr.strip() or proc.stdout.strip()).split())[-TOLD_LIMIT:]
        return stop.FAILED, f"レビューの答えを読めなかった(終了コード {proc.returncode}): {told or '出力が無い'}"
    return stop.read_answer(answer)


def with_heading(text: str | None) -> str:
    return "" if text is None else f"\n{stop.LEDGER_HEADING}\n\n{text}"


def branch(root: Path, base: str) -> Target:
    changed = gitio.changed_since(root, base)
    kept = gitio.show(root, f"HEAD:{ledger.LEDGER_FILE}") if ledger.LEDGER_FILE in changed else None
    return Target(gitio.diff_text(root, f"{base}...HEAD"), with_heading(kept))


def worktree(root: Path, since: str) -> Target:
    changed = gitio.changed_against(root, since)
    tracked = gitio.diff_text(root, since)
    path = root / ledger.LEDGER_FILE
    kept = path.read_text(encoding="utf-8") if ledger.LEDGER_FILE in changed and path.is_file() else None
    return Target(tracked + stop.untracked_text(root, changed, tracked), with_heading(kept))


def examine(root: Path, target: Target, settings: ReviewSettings, asked: str | None = None) -> Review:
    agent, chosen = reviewer(settings, asked)
    if not target.diff.strip():
        return Review(agent, UNCHANGED)

    def asking(place: Path, prompt: str) -> tuple[str, str]:
        return ask(chosen, settings.timeout, place, prompt)

    return Review(agent, *stop.review(root, target.diff, (), NOT_CHECKED + target.ledger, asking))


def render(found: Review) -> str:
    if found.kind == UNCHANGED:
        return f"合格: {UNCHANGED}(レビューを呼んでいない)"
    if found.kind == stop.AGREED:
        return f"合格: 別のモデル({found.agent})の指摘は無い"
    if found.kind == stop.FOUND:
        return f"不合格: 別のモデル({found.agent})の指摘が {len(found.findings())}件ある\n{stop.indented(found.text)}"
    return (
        f"別のモデル({found.agent})のレビューを受けられなかった: {found.text}。"
        f"直し方: {found.agent} を単独で起動して、ログインと使用量の上限を確かめる。別のエージェントに頼むなら --agent で選ぶ"
    )
