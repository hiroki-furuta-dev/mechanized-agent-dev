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
RECORD = 'echo "count=$PARTS" >> "$GITHUB_OUTPUT"'
SHARE = " --part ${{ matrix.part }}/3 --share ../parts"
JOIN = " --part ${{ matrix.part }}/3 --join ../parts"
STRICT_COMMAND = 'uv run --project ../tool mad check --base "$BASE"'
STRICT_ENTRY = f"{STRICT_COMMAND} $FIRST | tee {STRICT_LOG}"
PROTECTED_LINE = "NG protected "
PROTECTED_FOUND = f"if grep -q '^{PROTECTED_LINE}' {STRICT_LOG}; then echo changed=true >> \"$GITHUB_OUTPUT\"; fi"
COPIED_TOOL = '"$RUNNER_TEMP/tool"'
COPY_ENTRY = f'uv run --locked python -P -c "$TOOL_COPY" {COPIED_TOOL}'
COPY_CODE = (
    "import pathlib, shutil, sys, mechanized_agent_dev as tool; "
    "shutil.copytree(pathlib.Path(tool.__file__).parent, pathlib.Path(sys.argv[1], tool.__name__))"
)
APPROVED_COMMAND = f'uv run --no-sync python -c "$TOOL_ENTRY" {COPIED_TOOL} check --base "$BASE"'
APPROVED_ENTRY = f"{APPROVED_COMMAND} $FIRST"
STRICT_JOBS = ("check-strict", "strict-rest", "strict-late")
LOOSE_JOBS = ("check-without-protected", "loose-rest", "loose-late")
UPLOAD = "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"
DOWNLOAD = "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333"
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
    assert runs(found["check-strict"]) == [RECORD, GUARD, MERGE, STRICT_ENTRY, PROTECTED_FOUND]
    approved = [GUARD, MERGE, "uv sync --locked", COPY_ENTRY]
    assert runs(found["check-without-protected"]) == [RECORD, *approved, APPROVED_ENTRY]
    assert runs(found["strict-rest"]) == [GUARD, MERGE, STRICT_COMMAND + SHARE]
    assert runs(found["strict-late"]) == [GUARD, MERGE, STRICT_COMMAND + JOIN]
    assert runs(found["loose-rest"]) == [*approved, APPROVED_COMMAND + SHARE]
    assert runs(found["loose-late"]) == [*approved, APPROVED_COMMAND + JOIN]
    for name in (*STRICT_JOBS, *LOOSE_JOBS):
        assert found[name].count("path: tool") == 1 and found[name].count("path: work") == 1
        assert "working-directory: work" in found[name]
    for name in LOOSE_JOBS:
        assert found[name].count(TOOL_SOURCE) == 1 and found[name].count(f"TOOL_COPY: {COPY_CODE}\n") == 1


def test_the_approved_ci_job_takes_the_tool_from_the_environment_of_the_base() -> None:
    found = jobs()
    for name, entry in zip(
        LOOSE_JOBS, (APPROVED_ENTRY, APPROVED_COMMAND + SHARE, APPROVED_COMMAND + JOIN), strict=True
    ):
        assert f"- run: {COPY_ENTRY}\n        working-directory: tool\n" in found[name]
        assert f"- run: {entry}\n        working-directory: work\n" in found[name]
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
    assert (
        "outputs:\n      parts: ${{ steps.parts.outputs.count }}\n      protected: ${{ steps.protected.outputs.changed }}\n"
        in strict
    )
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


def test_every_ci_job_checks_the_head_of_the_pull_request_merged_into_the_base() -> None:
    found = jobs()
    for name in (*STRICT_JOBS, *LOOSE_JOBS):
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
    for name in STRICT_JOBS:
        assert "MAD_ALLOW_PROTECTED" not in found[name]
    for name in LOOSE_JOBS:
        assert found[name].count('MAD_ALLOW_PROTECTED: "1"') == 1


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
    everyone = (
        "check-strict, strict-rest, strict-late, protected-change, check-without-protected, loose-rest, loose-late"
    )
    assert f"needs: [{everyone}]\n" in verdict and "if: always()\n" in verdict


def verdict_script() -> str:
    lines = jobs()["check"].split("      - run: |\n", 1)[1].splitlines()
    return "\n".join(line.strip() for line in lines)


WHOLE = {"STRICT_PARTS": "1", "STRICT_SPLIT": "skipped/skipped", "LOOSE_PARTS": "", "LOOSE_SPLIT": "skipped/skipped"}
SPLIT = {"STRICT_PARTS": "3", "STRICT_SPLIT": "success/success", "LOOSE_PARTS": "", "LOOSE_SPLIT": "skipped/skipped"}
PASSED = {"STRICT": "success", "APPROVAL": "skipped", "LOOSE": "skipped"}
APPROVED = {"STRICT": "failure", "APPROVAL": "success", "LOOSE": "success"}
FAILED_FIRST = {"STRICT_SPLIT": "success/skipped"}


def green(*tables: dict[str, str]) -> bool:
    values = {key: value for table in tables for key, value in table.items()}
    script = verdict_script()
    assert all(f"${key}" in script for key in values) and len(values) == 7
    proc = subprocess.run(["bash", "-e", "-c", script], env={**os.environ, **values}, check=False)
    return proc.returncode == 0


def test_the_required_job_is_green_only_when_every_needed_part_passed() -> None:
    assert green(WHOLE, PASSED)
    assert green(SPLIT, PASSED)
    assert green(WHOLE, APPROVED, {"LOOSE_PARTS": "1"})
    assert green(SPLIT, APPROVED, FAILED_FIRST, {"LOOSE_PARTS": "3", "LOOSE_SPLIT": "success/success"})
    for result in ("failure", "cancelled", "skipped", ""):
        assert not green(WHOLE, PASSED, {"STRICT": result})
        assert not green(SPLIT, PASSED, {"STRICT": result})
        assert not green(SPLIT, PASSED, {"STRICT_SPLIT": f"{result}/success"})
        assert not green(SPLIT, PASSED, {"STRICT_SPLIT": f"success/{result}"})
        assert not green(WHOLE, APPROVED, {"LOOSE_PARTS": "1", "APPROVAL": result})
        assert not green(WHOLE, APPROVED, {"LOOSE_PARTS": "1", "LOOSE": result})
        for split in (f"{result}/success", f"success/{result}"):
            assert not green(SPLIT, APPROVED, FAILED_FIRST, {"LOOSE_PARTS": "3", "LOOSE_SPLIT": split})
    for count in ("", "2"):
        assert not green(WHOLE, PASSED, {"STRICT_PARTS": count})
        assert not green(SPLIT, PASSED, {"STRICT_PARTS": count})


def test_a_split_that_is_switched_off_in_the_middle_is_not_green() -> None:
    assert not green(SPLIT, PASSED, {"STRICT_SPLIT": "skipped/skipped"})
    assert not green(SPLIT, APPROVED, FAILED_FIRST, {"LOOSE_PARTS": "3", "LOOSE_SPLIT": "skipped/skipped"})
    found = jobs()
    for name in ("check-strict", "check-without-protected"):
        assert "      parts: ${{ steps.parts.outputs.count }}\n" in found[name]
        assert f"      - id: parts\n        run: {RECORD}\n" in found[name]


def test_the_checks_are_split_only_when_the_variable_is_three() -> None:
    workflow, found = read(WORKFLOW), jobs()
    assert "  PARTS: ${{ vars.MAD_PARTS == '3' && '3' || '1' }}\n" in workflow
    assert "  FIRST: ${{ vars.MAD_PARTS == '3' && '--part 0/3 --share ../parts' || '' }}\n" in workflow
    assert "    if: vars.MAD_PARTS == '3'\n" in found["strict-rest"] and "needs:" not in found["strict-rest"]
    assert (
        "needs: [check-strict, strict-rest]\n    if: needs.check-strict.outputs.parts == '3'\n" in found["strict-late"]
    )
    approval = "always() && needs.protected-change.result == 'success'"
    assert f"needs: [protected-change]\n    if: {approval} && vars.MAD_PARTS == '3'\n" in found["loose-rest"]
    late = found["loose-late"]
    assert "needs: [check-without-protected, loose-rest]\n" in late and "needs.loose-rest.result == 'success'\n" in late
    assert "needs.check-without-protected.result == 'success'" in late
    assert "needs.check-without-protected.outputs.parts == '3'" in late
    for name, numbers in {
        "strict-rest": "1, 2",
        "strict-late": "0, 1, 2",
        "loose-rest": "1, 2",
        "loose-late": "0, 1, 2",
    }.items():
        assert f"      fail-fast: false\n      matrix:\n        part: [{numbers}]\n" in found[name]


def test_the_records_of_the_two_kinds_of_run_are_kept_apart() -> None:
    found = jobs()
    for kind, (first, rest, late) in {"strict": STRICT_JOBS, "loose": LOOSE_JOBS}.items():
        assert (
            f"- uses: {UPLOAD}\n        if: env.PARTS == '3'\n        with:\n          name: {kind}-0\n" in found[first]
        )
        assert f"- uses: {UPLOAD}\n        with:\n          name: {kind}-${{{{ matrix.part }}}}\n" in found[rest]
        assert f"- uses: {DOWNLOAD}\n        with:\n          pattern: {kind}-*\n          path: parts\n" in found[late]
        assert found[late].index(GUARD) < found[late].index(DOWNLOAD)
        for name in (first, rest):
            assert "          path: parts\n          if-no-files-found: error\n" in found[name]


def test_required_ci_job_cannot_be_skipped() -> None:
    found = jobs()
    assert [line.strip() for line in found["check"].splitlines() if line.strip().startswith("if:")] == ["if: always()"]
    workflow = read(WORKFLOW)
    assert "paths" not in workflow and "continue-on-error" not in workflow


def test_instruction_file_names_the_entry() -> None:
    assert f"`{ENTRY}`" in read("AGENTS.md")
