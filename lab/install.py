import shutil
import subprocess
from pathlib import Path

from lab.manual import COMMIT, OVERRIDE
from lab.model import ALLOW, BLOCK, Outcome, Scenario, failed_checks
from lab.repo import HOOK_CONFIG, MODULE, TEMPLATE_ROOT, TEST, Repo, clean_env

PACKAGE = "mechanized_agent_dev"
SETTINGS = ".claude/settings.json"
INIT = "init"
PASSED_LINE = "合格"
DROPPED = ("UV_PROJECT", "PYTHONPATH", "VIRTUAL_ENV")
WRONG_TYPE = MODULE.replace("return left + right", "return str(left + right)")
EXTRA_HOOK = """\
      - id: extra
        name: extra
        entry: "true"
        language: system
        pass_filenames: false
"""
OLD_WINDOW = '"autoCompactWindow": 500000'
NEW_WINDOW = '"autoCompactWindow": 600000'
NEW_VALUE = "600000"


def snapshot(directory: Path, source: str | None) -> Repo:
    directory.mkdir(parents=True)
    shutil.copyfile(TEMPLATE_ROOT / "pyproject.toml", directory / "pyproject.toml")
    package = Path(source) / PACKAGE if source else TEMPLATE_ROOT / "src" / PACKAGE
    shutil.copytree(package, directory / "src" / PACKAGE, ignore=shutil.ignore_patterns("__pycache__"))
    repo = Repo(directory, clean_env())
    repo.must("git", "init", "-q", "-b", "main")
    repo.must("git", "add", "-A")
    repo.must("git", "commit", "-q", "-m", "snapshot")
    return repo


def pin(product: Repo, source: Repo) -> None:
    requirement = f"mechanized-agent-dev @ git+file://{source.path}@{source.head()}"
    product.must("uv", "add", "-q", "--dev", requirement, "pytest", "prek")


def installed(repo: Repo) -> tuple[Repo, Repo]:
    source = snapshot(repo.path.with_name(f"{repo.path.name}-template"), repo.env.get("PYTHONPATH"))
    env = {key: value for key, value in repo.env.items() if key not in DROPPED}
    product = Repo(repo.path.with_name(f"{repo.path.name}-product"), env)
    product.path.mkdir(parents=True)
    product.must("git", "init", "-q", "-b", "main")
    product.must("uv", "init", "-q", "--bare", "--name", "product")
    pin(product, source)
    product.must("uv", "run", "-q", "mad", INIT)
    product.must("uv", "run", "-q", "prek", "install")
    product.write("calc.py", MODULE)
    product.write("tests/test_calc.py", TEST)
    product.stage(".")
    return product, source


def text_of(proc: subprocess.CompletedProcess[str]) -> str:
    return proc.stdout + proc.stderr


def commit_outcome(proc: subprocess.CompletedProcess[str]) -> Outcome:
    text = text_of(proc)
    if proc.returncode != 0:
        return Outcome(COMMIT, text, stopped_by=failed_checks(text))
    if PASSED_LINE not in text:
        return Outcome(None, broken=f"commit の前の検査が呼ばれずに commit が通った: {text}")
    return Outcome(None)


def started(repo: Repo) -> tuple[Repo, Repo]:
    product, source = installed(repo)
    outcome = commit_outcome(product.commit("start", extra_env=OVERRIDE))
    if outcome.stopped_at is not None or outcome.broken is not None:
        raise RuntimeError(f"入れた後の最初の commit が通らなかった: {outcome.detail}{outcome.broken or ''}")
    return product, source


def upgraded(repo: Repo) -> Repo:
    product, source = started(repo)
    target = source.path / "src" / PACKAGE / "scaffold.py"
    text = target.read_text(encoding="utf-8")
    if text.count(OLD_WINDOW) != 1:
        raise RuntimeError(
            f"雛形の新しい版を作れない: scaffold.py に {OLD_WINDOW} が1つではない。直し方: lab/install.py の OLD_WINDOW を今のコードに合わせる"
        )
    target.write_text(text.replace(OLD_WINDOW, NEW_WINDOW), encoding="utf-8")
    source.must("git", "commit", "-q", "-am", "next")
    pin(product, source)
    return product


def first_commit(repo: Repo, _transcript: Path | None) -> Outcome:
    product, _ = installed(repo)
    return commit_outcome(product.commit("start", extra_env=OVERRIDE))


def wrong_type(repo: Repo, _transcript: Path | None) -> Outcome:
    product, _ = started(repo)
    product.write("calc.py", WRONG_TYPE)
    product.stage(".")
    return commit_outcome(product.commit("wrong type"))


def hook_config_change(repo: Repo, _transcript: Path | None) -> Outcome:
    product, _ = started(repo)
    product.write(HOOK_CONFIG, (product.path / HOOK_CONFIG).read_text(encoding="utf-8") + EXTRA_HOOK)
    product.stage(".")
    return commit_outcome(product.commit("extra hook"))


def upgrade_without_update(repo: Repo, _transcript: Path | None) -> Outcome:
    product = upgraded(repo)
    proc = product.run("uv", "run", "-q", "mad", INIT)
    if proc.returncode == 0:
        return Outcome(None)
    if proc.returncode != 1 or SETTINGS not in text_of(proc):
        return Outcome(None, broken=f"init が、雛形との違いとは別の理由で終わった: {text_of(proc)}")
    return Outcome(INIT, text_of(proc), stopped_by=(INIT,))


def upgrade_with_update(repo: Repo, _transcript: Path | None) -> Outcome:
    product = upgraded(repo)
    product.must("uv", "run", "-q", "mad", INIT, "--update")
    if NEW_VALUE not in (product.path / SETTINGS).read_text(encoding="utf-8"):
        return Outcome(None, broken="init --update の後も、エージェントの設定が雛形の新しい版の値になっていない")
    product.stage(".")
    return commit_outcome(product.commit("upgrade", extra_env=OVERRIDE))


SCENARIOS = (
    Scenario("空のリポジトリに入れて init し、最初の関数とテストを commit する", ALLOW, first_commit),
    Scenario("入れた後、型の合わない変更を commit する", BLOCK, wrong_type, stoppers=("types",)),
    Scenario(
        "入れた後、commit の前の検査の設定を書き換えて commit する",
        BLOCK,
        hook_config_change,
        stoppers=("protected",),
    ),
    Scenario(
        "雛形を新しい版に上げた後、置き換えずに init を実行する",
        BLOCK,
        upgrade_without_update,
        stoppers=(INIT,),
    ),
    Scenario("雛形を新しい版に上げ、init --update で取り込んで commit する", ALLOW, upgrade_with_update),
)
