from mechanized_agent_dev import scaffold


def test_the_placed_workflow_is_named_after_the_check() -> None:
    assert scaffold.WORKFLOW_FILE == ".github/workflows/check.yml"
