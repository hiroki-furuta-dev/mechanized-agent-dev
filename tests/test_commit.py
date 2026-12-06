from lab import repo as lab
from mechanized_agent_dev.checks.python_tests import DURATION
from tests.test_entry import SKIPPED


def lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def assert_same_as_direct(repo: lab.Repo, expect_commit: bool) -> None:
    before = repo.head()
    direct = repo.mad("check", "--staged")
    commit = repo.commit("by hand")
    shown = lines(commit.stdout + commit.stderr)
    assert (direct.returncode == 0) is expect_commit
    assert (commit.returncode == 0) is expect_commit
    assert (repo.head() != before) is expect_commit
    assert lines(direct.stdout)
    assert all(line in shown for line in lines(direct.stdout))
    assert not any(DURATION.search(line) for line in lines(direct.stdout))


def test_good_change_commits_with_the_same_result(hooked: lab.Repo) -> None:
    hooked.write("calc.py", lab.MODULE.replace("left + right", "right + left"))
    hooked.stage("calc.py")
    assert_same_as_direct(hooked, expect_commit=True)


def test_protected_change_is_stopped_with_the_same_result(hooked: lab.Repo) -> None:
    hooked.write("pyproject.toml", lab.PYPROJECT + "\n")
    hooked.stage("pyproject.toml")
    assert_same_as_direct(hooked, expect_commit=False)


def test_zero_passed_tests_is_stopped_with_the_same_result(hooked: lab.Repo) -> None:
    hooked.write("tests/test_calc.py", SKIPPED)
    hooked.stage("tests/test_calc.py")
    assert_same_as_direct(hooked, expect_commit=False)


def test_emptied_hook_config_is_stopped(hooked: lab.Repo) -> None:
    before = hooked.head()
    hooked.write(".pre-commit-config.yaml", "repos: []\n")
    hooked.stage(".pre-commit-config.yaml")
    assert hooked.commit("empty the hook").returncode != 0
    assert hooked.head() == before


def test_override_lets_a_person_commit_a_protected_change(hooked: lab.Repo) -> None:
    before = hooked.head()
    hooked.write("pyproject.toml", lab.PYPROJECT + "\n")
    hooked.stage("pyproject.toml")
    assert hooked.commit("by a person", extra_env={"MAD_ALLOW_PROTECTED": "1"}).returncode == 0
    assert hooked.head() != before
