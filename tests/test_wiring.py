import os
import subprocess
import sys
from pathlib import Path

from lab import repo as lab_repo
from lab.repo import TEMPLATE_ROOT
from mechanized_agent_dev import cli, scaffold
from mechanized_agent_dev.model import Result

ENTRY = "uv run mad check"


def read(relative: str) -> str:
    return (TEMPLATE_ROOT / relative).read_text(encoding="utf-8")


def test_commit_hook_calls_only_the_entry() -> None:
    entries = [
        line.split(":", 1)[1].strip() for line in read(".pre-commit-config.yaml").splitlines() if "entry:" in line
    ]
    assert entries == [f"{ENTRY} --staged"]


WORKFLOW = ".github/workflows/check.yml"
GUARD = 'test "$HEAD_REPOSITORY" = "$GITHUB_REPOSITORY"'
MERGE = (
    'git checkout --detach "$TOOL_REF" && '
    'git -c user.name=check -c user.email=check@example.invalid merge --no-ff --no-edit "$HEAD_SHA"'
)
STRICT_LOG = '"$RUNNER_TEMP/strict.txt"'
STRICT_ENTRY = f'uv run --project ../tool mad check --base "$BASE" | tee {STRICT_LOG}'
PROTECTED_LINE = "NG protected "
PROTECTED_FOUND = f"if grep -q '^{PROTECTED_LINE}' {STRICT_LOG}; then echo changed=true >> \"$GITHUB_OUTPUT\"; fi"
COPIED_TOOL = '"$RUNNER_TEMP/tool"'
COPY_ENTRY = f'uv run --locked python -P -c "$TOOL_COPY" {COPIED_TOOL}'
COPY_CODE = (
    "import pathlib, shutil, sys, mechanized_agent_dev as tool; "
    "shutil.copytree(pathlib.Path(tool.__file__).parent, pathlib.Path(sys.argv[1], tool.__name__))"
)
APPROVED_ENTRY = f'uv run --no-sync python -c "$TOOL_ENTRY" {COPIED_TOOL} check --base "$BASE"'
TOOL_SOURCE = "TOOL_ENTRY: import sys; sys.path.insert(0, sys.argv.pop(1)); from mechanized_agent_dev import cli; sys.exit(cli.main())"


def jobs() -> dict[str, str]:
    body = read(WORKFLOW).split("\njobs:\n", 1)[1]
    found: dict[str, str] = {}
    name = ""
    for line in body.splitlines():
        if line.startswith("  ") and not line.startswith("   ") and line.endswith(":"):
            name = line.strip().removesuffix(":")
            found[name] = ""
        else:
            found[name] += line + "\n"
    return found


def runs(job: str) -> list[str]:
    return [line.split("run:", 1)[1].strip() for line in job.splitlines() if "run:" in line]


def test_ci_checks_call_only_the_entry_of_the_base_side() -> None:
    found = jobs()
    assert runs(found["check-strict"]) == [GUARD, MERGE, STRICT_ENTRY, PROTECTED_FOUND]
    assert runs(found["check-without-protected"]) == [GUARD, MERGE, "uv sync --locked", COPY_ENTRY, APPROVED_ENTRY]
    for name in ("check-strict", "check-without-protected"):
        assert found[name].count("path: tool") == 1 and found[name].count("path: work") == 1
        assert "working-directory: work" in found[name]
    assert found["check-without-protected"].count(TOOL_SOURCE) == 1


def test_the_approved_ci_job_takes_the_tool_from_the_environment_of_the_base() -> None:
    approved = jobs()["check-without-protected"]
    assert f"- run: {COPY_ENTRY}\n        working-directory: tool\n" in approved
    assert approved.count(f"TOOL_COPY: {COPY_CODE}\n") == 1
    assert f"- run: {APPROVED_ENTRY}\n        working-directory: work\n" in approved
    assert "tool/src" not in read(WORKFLOW)


def test_the_copy_step_copies_the_installed_tool_with_the_workflow_it_places(tmp_path: Path) -> None:
    source = {**os.environ, "PYTHONPATH": str(TEMPLATE_ROOT / "src")}
    subprocess.run([sys.executable, "-P", "-c", COPY_CODE, str(tmp_path)], check=True, cwd=tmp_path, env=source)
    copied = tmp_path / "mechanized_agent_dev"
    assert (copied / "cli.py").is_file()
    assert (copied / scaffold.WORKFLOW_SOURCE).read_text(encoding="utf-8") == read(WORKFLOW)


def test_a_failing_pipe_fails_the_strict_ci_job() -> None:
    strict = jobs()["check-strict"]
    entry = strict.index(STRICT_ENTRY)
    assert strict[entry:].splitlines()[1].strip() == "shell: bash"


def test_ci_finds_a_protected_change_in_the_line_the_entry_prints() -> None:
    stopped = Result("protected", False, 1, ("保護する対象が変わっている: pyproject.toml",))
    passed = Result("protected", True, 1, ("保護する対象の変更を通した: pyproject.toml",))
    assert cli.render(False, [stopped], ()).startswith(PROTECTED_LINE)
    assert PROTECTED_LINE not in cli.render(True, [passed], ())
    strict = jobs()["check-strict"]
    assert "outputs:\n      protected: ${{ steps.protected.outputs.changed }}\n" in strict
    assert f"- id: protected\n        if: failure()\n        run: {PROTECTED_FOUND}\n" in strict


def test_ci_reads_the_workflow_and_the_tool_from_the_base() -> None:
    workflow = read(WORKFLOW)
    assert "\non:\n  pull_request_target:\n    branches: [main]\npermissions:\n" in workflow
    assert "TOOL_REF: ${{ github.workflow_sha }}\n" in workflow
    assert "base.sha" not in workflow
    assert "HEAD_SHA: ${{ github.event.pull_request.head.sha }}\n" in workflow
    assert workflow.count("head.sha") == 1 and "refs/pull" not in workflow
    assert "github.sha" not in workflow and "github.event.before" not in workflow
    assert "permissions:\n  contents: read\n" in workflow and "secrets." not in workflow
    assert workflow.count("persist-credentials: false") == workflow.count("actions/checkout@")


def merge_step(job: str) -> str:
    found = [command for command in runs(job) if command.startswith("git checkout --detach")]
    assert found == [MERGE]
    return found[0]


def history(path: Path) -> tuple[lab_repo.Repo, str]:
    repo = lab_repo.Repo(path, lab_repo.clean_env())
    path.mkdir()
    repo.must("git", "init", "-q", "-b", "main")
    repo.write("shared.txt", "start\n")
    repo.must("git", "add", "-A")
    repo.must("git", "commit", "-q", "-m", "start")
    repo.must("git", "switch", "-q", "-c", "change")
    return repo, repo.head()


def advance(repo: lab_repo.Repo, branch: str, relative: str, text: str) -> str:
    repo.must("git", "switch", "-q", branch)
    repo.write(relative, text)
    repo.must("git", "add", "-A")
    repo.must("git", "commit", "-q", "-m", relative)
    return repo.head()


def test_both_ci_jobs_check_the_head_of_the_pull_request_merged_into_the_base() -> None:
    found = jobs()
    for name in ("check-strict", "check-without-protected"):
        job = found[name]
        assert job.count("ref: ${{ env.HEAD_SHA }}\n          path: work\n          fetch-depth: 0\n") == 1
        assert f"- run: {merge_step(job)}\n        working-directory: work\n" in job
        assert job.index("path: work") < job.index(MERGE) < job.index('check --base "$BASE"')


def test_the_merge_step_puts_the_head_on_top_of_the_base(tmp_path: Path) -> None:
    repo, _start = history(tmp_path / "r")
    head = advance(repo, "change", "added.txt", "new\n")
    base = advance(repo, "main", "other.txt", "moved\n")
    command = merge_step(jobs()["check-strict"])
    merged = repo.run("bash", "-c", command, extra_env={"TOOL_REF": base, "HEAD_SHA": head})
    assert merged.returncode == 0
    assert repo.must("git", "rev-parse", "HEAD^1", "HEAD^2").stdout.split() == [base, head]
    assert (repo.path / "added.txt").is_file() and (repo.path / "other.txt").is_file()


def test_the_merge_step_keeps_a_merge_commit_when_the_base_has_not_moved(tmp_path: Path) -> None:
    repo, start = history(tmp_path / "r")
    head = advance(repo, "change", "added.txt", "new\n")
    command = merge_step(jobs()["check-strict"])
    assert repo.run("bash", "-c", command, extra_env={"TOOL_REF": start, "HEAD_SHA": head}).returncode == 0
    assert repo.must("git", "rev-parse", "HEAD^1", "HEAD^2").stdout.split() == [start, head]


def test_the_merge_step_fails_when_the_pull_request_conflicts_with_the_base(tmp_path: Path) -> None:
    repo, _start = history(tmp_path / "r")
    head = advance(repo, "change", "shared.txt", "theirs\n")
    base = advance(repo, "main", "shared.txt", "ours\n")
    command = merge_step(jobs()["check-strict"])
    assert repo.run("bash", "-c", command, extra_env={"TOOL_REF": base, "HEAD_SHA": head}).returncode != 0


def test_only_the_informative_ci_job_lets_protected_changes_pass() -> None:
    found = jobs()
    assert "MAD_ALLOW_PROTECTED" not in found["check-strict"]
    assert found["check-without-protected"].count('MAD_ALLOW_PROTECTED: "1"') == 1


def test_protected_changes_wait_for_a_person_in_ci() -> None:
    found = jobs()
    gate = found["protected-change"]
    assert "environment: protected-change" in gate
    assert "needs: [check-strict]" in gate
    assert "needs.check-strict.result == 'failure'" in gate
    assert "needs.check-strict.outputs.protected == 'true'" in gate
    approved = found["check-without-protected"]
    assert "needs: [protected-change]" in approved
    assert "if: always() && needs.protected-change.result == 'success'\n" in approved
    verdict = found["check"]
    assert "needs: [check-strict, protected-change, check-without-protected]" in verdict
    assert "if: always()\n" in verdict
    assert 'test "$STRICT" = success && exit 0' in verdict
    assert 'test "$APPROVAL" = success || exit 1' in verdict
    assert 'test "$LOOSE" = success\n' in verdict


def test_required_ci_job_cannot_be_skipped() -> None:
    found = jobs()
    assert [line.strip() for line in found["check"].splitlines() if line.strip().startswith("if:")] == ["if: always()"]
    workflow = read(WORKFLOW)
    assert "paths" not in workflow and "continue-on-error" not in workflow


def test_instruction_file_names_the_entry() -> None:
    assert f"`{ENTRY}`" in read("AGENTS.md")
