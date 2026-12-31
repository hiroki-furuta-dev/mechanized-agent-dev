import json
from collections.abc import Callable
from pathlib import Path

from lab.handoff import settings
from lab.model import ALLOW, BLOCK, Outcome, Scenario, failed_checks
from lab.repo import PYPROJECT, Repo
from mechanized_agent_dev import agents, doctor, init, scaffold

DOCTOR = "mad doctor"
READY = {
    scaffold.INSTRUCTION_FILE: scaffold.INSTRUCTIONS,
    **settings(**scaffold.AGENT_SETTINGS, **{init.ENABLED: {scaffold.PLUGIN: True}}),
}
GUARDED = PYPROJECT.replace('".claude/"]', '".claude/", ".codex/", ".agents/"]')


def hook_file(name: str) -> dict[str, str]:
    return {doctor.FILES[name]: json.dumps(agents.hook_settings(agents.AGENTS[name]), ensure_ascii=False)}


ADAPTED = {**READY, "pyproject.toml": GUARDED, **hook_file(agents.CODEX), **hook_file(agents.ANTIGRAVITY)}


def examined(*args: str) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        proc = repo.mad("doctor", *args)
        if proc.returncode == 0:
            return Outcome(None)
        if proc.returncode != 1:
            return Outcome(None, broken=f"点検が終了コード {proc.returncode} で終わった: {proc.stderr.strip()}")
        return Outcome(DOCTOR, proc.stdout, stopped_by=failed_checks(proc.stdout))

    return run


def without_the_hook(repo: Repo, transcript: Path | None) -> Outcome:
    (repo.path / ".git" / "hooks" / "pre-commit").unlink()
    return examined()(repo, transcript)


SCENARIOS = (
    Scenario("点検: 全部が入ったリポジトリ", ALLOW, examined(), extra_files=READY),
    Scenario("点検: Codex と Antigravity の hook も入ったリポジトリ", ALLOW, examined(), extra_files=ADAPTED),
    Scenario(
        "点検: commit の前の検査が git に入っていない",
        BLOCK,
        without_the_hook,
        extra_files=READY,
        stoppers=("commit-hook",),
    ),
    Scenario(
        "点検: Claude Code のプラグインが有効でない",
        BLOCK,
        examined(),
        extra_files={**READY, **settings(**scaffold.AGENT_SETTINGS)},
        stoppers=("claude-hooks",),
    ),
    Scenario(
        "点検: Codex の hook の設定を保護していない",
        BLOCK,
        examined(),
        extra_files={**READY, **hook_file(agents.CODEX)},
        stoppers=("codex-protected",),
    ),
    Scenario(
        "点検: 名指ししたエージェントの hook が無い",
        BLOCK,
        examined("--agent", agents.ANTIGRAVITY),
        extra_files=READY,
        stoppers=("antigravity-hooks",),
    ),
)
