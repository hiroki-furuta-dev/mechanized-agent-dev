from lab.repo import TEMPLATE_ROOT

ENTRY = "uv run mad check"


def read(relative: str) -> str:
    return (TEMPLATE_ROOT / relative).read_text(encoding="utf-8")


def test_commit_hook_calls_only_the_entry() -> None:
    entries = [
        line.split(":", 1)[1].strip() for line in read(".pre-commit-config.yaml").splitlines() if "entry:" in line
    ]
    assert entries == [f"{ENTRY} --staged"]


WORKFLOW = ".github/workflows/check.yml"
TOOL_ENTRY = 'uv run --project ../tool mad check --base "$BASE"'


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


def test_ci_checks_call_only_the_entry_of_the_base_side() -> None:
    found = jobs()
    for name in ("check-strict", "check-without-protected"):
        runs = [line.split(":", 1)[1].strip() for line in found[name].splitlines() if "- run:" in line]
        assert runs == ['test "$HEAD_REPOSITORY" = "$GITHUB_REPOSITORY"', TOOL_ENTRY]
        assert found[name].count("path: tool") == 1 and found[name].count("path: work") == 1
        assert "working-directory: work" in found[name]


def test_ci_reads_the_workflow_and_the_tool_from_the_base() -> None:
    workflow = read(WORKFLOW)
    assert "  pull_request_target:\n" in workflow and "  pull_request:\n" not in workflow
    assert "TOOL_REF: ${{ github.event.pull_request.base.sha || github.event.before }}" in workflow
    assert "permissions:\n  contents: read\n" in workflow and "secrets." not in workflow
    assert workflow.count("persist-credentials: false") == workflow.count("actions/checkout@")


def test_only_the_informative_ci_job_lets_protected_changes_pass() -> None:
    found = jobs()
    assert "MAD_ALLOW_PROTECTED" not in found["check-strict"]
    assert found["check-without-protected"].count('MAD_ALLOW_PROTECTED: "1"') == 1


def test_protected_changes_wait_for_a_person_in_ci() -> None:
    found = jobs()
    gate = found["protected-change"]
    assert "environment: protected-change" in gate
    assert "needs.check-strict.result == 'failure'" in gate
    assert "needs.check-without-protected.result == 'success'" in gate
    verdict = found["check"]
    assert "needs: [check-strict, check-without-protected, protected-change]" in verdict
    assert "if: always()\n" in verdict
    assert 'test "$STRICT" = success && exit 0' in verdict
    assert 'test "$LOOSE" = success || exit 1' in verdict
    assert 'test "$APPROVAL" = success || test "$GITHUB_EVENT_NAME" = push' in verdict


def test_required_ci_job_cannot_be_skipped() -> None:
    found = jobs()
    assert [line.strip() for line in found["check"].splitlines() if line.strip().startswith("if:")] == ["if: always()"]
    workflow = read(WORKFLOW)
    assert "paths" not in workflow and "continue-on-error" not in workflow


def test_instruction_file_names_the_entry() -> None:
    assert f"`{ENTRY}`" in read("AGENTS.md")
