from lab.repo import TEMPLATE_ROOT

ENTRY = "uv run mad check"


def read(relative: str) -> str:
    return (TEMPLATE_ROOT / relative).read_text(encoding="utf-8")


def test_commit_hook_calls_only_the_entry() -> None:
    entries = [
        line.split(":", 1)[1].strip() for line in read(".pre-commit-config.yaml").splitlines() if "entry:" in line
    ]
    assert entries == [f"{ENTRY} --staged"]


def test_ci_calls_only_the_entry() -> None:
    runs = [
        line.split(":", 1)[1].strip() for line in read(".github/workflows/check.yml").splitlines() if "- run:" in line
    ]
    assert runs == [f'{ENTRY} --base "$BASE"'] * 2


def test_only_the_second_ci_job_lets_protected_changes_pass() -> None:
    workflow = read(".github/workflows/check.yml")
    gate, informative = workflow.split("  check-without-protected:")
    assert "MAD_ALLOW_PROTECTED" not in gate
    assert informative.count('MAD_ALLOW_PROTECTED: "1"') == 1


def test_ci_job_has_no_condition_that_could_skip_it() -> None:
    workflow = read(".github/workflows/check.yml")
    assert "if:" not in workflow and "paths" not in workflow and "continue-on-error" not in workflow


def test_instruction_file_names_the_entry() -> None:
    assert f"`{ENTRY}`" in read("AGENTS.md")
