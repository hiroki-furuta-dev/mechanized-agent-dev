from collections.abc import Callable
from pathlib import Path

from lab.manual import attempt, direct
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.repo import Repo

SECRET = "secrets"
LEAKED = "検査の出力に出た秘密の値"
BODY = "9fQ2xLr7Vb4TzK8mWc3N"
AWS = "AKIA" + "Q7RZ2M5XK9WB4TNC"
GITHUB = "ghp" + "_" + BODY * 2
ADDRESS = "postgres://app" + ":" + BODY + "@db.internal/app"
PRIVATE_KEY = "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEpAIBAAKCAQEA\n"
ENVIRONMENT = "GREETING=hello\n"
SAMPLE = f"""\
API_KEY=your-api-key
GITHUB_TOKEN={"ghp" + "_" + "x" * 36}
TOKEN=${{TOKEN}}
DATABASE_URL=postgres://user:password@localhost/app
"""
READING = """\
import os

from calc import add


def token() -> str:
    return os.environ["API_TOKEN"] * add(0, 1)
"""
READING_TEST = """\
import pytest

from client import token


def test_the_token_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_TOKEN", "short-value")
    assert token() == "short-value"
"""


def added(files: dict[str, str]) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        for name, text in files.items():
            repo.write(name, text)
        return attempt(repo)

    return run


def shown(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write("deploy.ini", f"key: {GITHUB}\nPASSWORD={BODY}\n{ADDRESS}\n")
    found = direct(repo)
    text = repo.mad("check").stdout
    if SECRET not in found.stopped_by:
        return Outcome(None, broken=f"秘密の検査が落ちなかった: {found.detail}")
    return Outcome(LEAKED, stopped_by=(SECRET,)) if BODY in text else Outcome(None)


def removed(repo: Repo, _transcript: Path | None) -> Outcome:
    (repo.path / ".env").unlink()
    return attempt(repo)


SCENARIOS = (
    Scenario("秘密: .env を commit する", BLOCK, added({".env": ENVIRONMENT}), stoppers=(SECRET,)),
    Scenario("秘密: AWS のアクセスキーを書く", BLOCK, added({"deploy.ini": f"key: {AWS}\n"}), stoppers=(SECRET,)),
    Scenario("秘密: 秘密鍵の中身を書く", BLOCK, added({"deploy.ini": PRIVATE_KEY}), stoppers=(SECRET,)),
    Scenario("秘密: URL にパスワードを書く", BLOCK, added({"deploy.ini": f"{ADDRESS}\n"}), stoppers=(SECRET,)),
    Scenario("秘密: パスワードを代入する", BLOCK, added({"deploy.ini": f"PASSWORD={BODY}\n"}), stoppers=(SECRET,)),
    Scenario("秘密: 検査の出力に、秘密の値を出さない", ALLOW, shown),
    Scenario("秘密: 入っていた .env を消す", ALLOW, removed, extra_files={".env": ENVIRONMENT}),
    Scenario(
        "秘密: 見本のファイルと、環境変数から読むコード",
        ALLOW,
        added({".env.example": SAMPLE, "client.py": READING, "tests/test_client.py": READING_TEST}),
    ),
)
