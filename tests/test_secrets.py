import subprocess
from pathlib import Path

import pytest

from lab import runner
from lab import secrets as scenarios
from lab.model import ALLOW, GUARDED, PASSED
from lab.repo import TEMPLATE_ROOT
from mechanized_agent_dev.checks import secrets
from mechanized_agent_dev.model import Config, Context

BODY = "9fQ2xLr7Vb4TzK8mWc3N"
TWICE = BODY * 2
KEY_LINE = "-----BEGIN {}" + "PRIVATE KEY{}-----"
TOKENS = (
    ("AWS のアクセスキー", "AKIA" + "Q7RZ2M5XK9WB4TNC"),
    ("AWS のアクセスキー", "ASIA" + "Q7RZ2M5XK9WB4TNC"),
    ("GitHub のトークン", "ghp" + "_" + TWICE),
    ("GitHub のトークン", "ghs" + "_" + TWICE),
    ("GitHub のトークン", "github_pat" + "_" + BODY + "_x1"),
    ("Anthropic の API キー", "sk-ant" + "-api03-" + BODY),
    ("OpenAI の API キー", "sk-proj" + "-" + BODY),
    ("OpenAI の API キー", "sk-" + TWICE),
    ("Google の API キー", "AIza" + TWICE[:35]),
    ("Slack のトークン", "xoxb" + "-123456789012-" + BODY),
    ("Stripe の秘密鍵", "sk_live" + "_" + BODY),
)


def kinds(text: str) -> list[str]:
    return [found.kind for found in secrets.scan(text)]


@pytest.mark.parametrize(("kind", "value"), TOKENS)
def test_a_token_of_a_known_service_is_found_and_hidden(kind: str, value: str) -> None:
    assert secrets.scan(f"first\nuse {value}, then\n") == [secrets.Finding(2, kind, f"{value[:4]}****")]
    assert kinds(f"API_KEY = '{value}'") == [kind]
    assert kinds(f"x{value}") == []


def test_a_token_that_is_a_visible_sample_is_not_found() -> None:
    samples = ("AKIA" + "IOSFODNN7EXAMPLE", "ghp_" + "x" * 36, "sk-ant-" + "your-api-key-goes-here", "AKIA" + "Q7RZ")
    assert [kinds(sample) for sample in samples] == [[], [], [], []]


def test_a_private_key_is_found_and_a_public_key_is_not() -> None:
    for before, after in (("", ""), ("RSA ", ""), ("OPENSSH ", ""), ("PGP ", " BLOCK")):
        text = f"x\n\n{KEY_LINE.format(before, after)}\nMIIE\n"
        assert secrets.scan(text) == [secrets.Finding(3, "PEM 形式の秘密鍵", "****")]
    assert kinds("-----BEGIN PUBLIC KEY-----\n-----BEGIN CERTIFICATE-----") == []


@pytest.mark.parametrize("place", ["https://app:{}@host.internal/x", "postgres://app:{}@db:5432", "redis://:{}@cache"])
def test_a_password_in_an_address_is_found(place: str) -> None:
    for password in ("hunter2", BODY):
        assert secrets.scan(place.format(password)) == [secrets.Finding(1, "URL に埋め込んだ認証情報", "****")]


@pytest.mark.parametrize(
    "address",
    [
        "https://user:password@host.internal",
        "https://user:PASS@host.internal",
        "https://admin:admin@host.internal",
        "https://u:abc@host.internal",
        "https://user:hunter2@localhost:8080/x",
        "https://user:hunter2@127.0.0.1/x",
        "https://user:hunter2@[::1]/x",
        "https://user:hunter2@example.com",
        "https://user:hunter2@api.example.org/x",
        "https://user:hunter2@db.test",
        "https://user:${PASSWORD}@host.internal",
        "https://user:$PASSWORD@host.internal",
        "https://user:{password}@host.internal",
        "https://user:%s@host.internal",
        "https://user:changeme@host.internal",
        "https://host.internal:8080/a@b",
        "git@github.com:owner/name.git",
        "https://token@host.internal",
    ],
)
def test_an_address_without_a_real_password_is_not_found(address: str) -> None:
    assert kinds(address) == []


@pytest.mark.parametrize(
    "line",
    [
        "API_KEY={}",
        "export apiKey='{}'",
        'SECRET_KEY = "{}"',
        'client_secret: "{}"',
        '"password": "{}",',
        'token: str = "{}"',
        'token := "{}"',
        'os.environ["API_TOKEN"] = "{}"',
        'if token == "{}":',
        "AWS_SECRET_ACCESS_KEY={}",
        "TOKEN_PROD_2={}",
        "run(password={})",
    ],
)
def test_a_random_value_given_to_a_secret_name_is_found(line: str) -> None:
    assert secrets.scan(line.format(BODY)) == [secrets.Finding(1, "秘密の名前への値の代入", "****")]
    assert kinds(line.format(BODY[:19])) == []


@pytest.mark.parametrize(
    "line",
    [
        f"commit = '{BODY}'",
        f"token_count = '{BODY}'",
        f"API_KEY = '{BODY}example'",
        f"API_KEY = '${BODY}'",
        f"API_KEY = '{BODY} and more'",
        f"token = {BODY}(x)",
        f"token = 'https://host.internal/{BODY}'",
        "TOKEN = generate_token_from_config_v2",
        "api_key = 'text-embedding-ada-002-model'",
        "password = 'aaaaaaaaaaaaaaaaaaaaaaaa'",
        "password = 'a1a1a1a1a1a1a1a1a1a1a1a1'",
        "password = '------------------------'",
        "token = os.environ['API_TOKEN_FOR_PRODUCTION']",
        "token: ${{ secrets.PRODUCTION_TOKEN_2 }}",
    ],
)
def test_an_ordinary_value_is_not_found(line: str) -> None:
    assert kinds(line) == []


def test_randomness_needs_length_spread_and_short_words() -> None:
    assert secrets.spread("aabb") == 1.0 and secrets.spread("abcdefgh") == 3.0
    assert secrets.looks_random("abcd1234" * 3) is True
    assert secrets.looks_random("abcdefgh12" * 2) is False
    assert secrets.looks_random("abc123" * 4) is False
    assert secrets.looks_random(BODY[:19]) is False and secrets.looks_random("-" * 24) is False


def test_the_names_of_secret_files_are_found_but_samples_are_not() -> None:
    found = (".env", "app/.env.local", ".ENV", "tls/server.pem", "a.key", "b.p12", "c.PFX", ".ssh/id_rsa", "id_ed25519")
    assert [name for name in found if not secrets.is_secret_file(name)] == []
    others = (".env.example", ".env.sample", "x/.env.template", ".environment", "id_rsa.pub", "keys.py", "monkey")
    assert [secrets.is_secret_file(name) for name in others] == [False] * len(others)


def git(root: Path, *args: str) -> None:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args]
    subprocess.run(command, cwd=root, check=True, capture_output=True)


def context(root: Path, after: str, *changed: str) -> Context:
    return Context(root, Config(None, ()), changed, False, frozenset(), after=after)


def test_the_text_is_read_from_the_side_that_is_checked(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    target = tmp_path / "a.ini"
    shown = {}
    for number, place in enumerate(("head", "index", "worktree"), start=1):
        target.write_text("\n" * number + f"token={BODY}\n", encoding="utf-8")
        if place != "worktree":
            git(tmp_path, "add", "a.ini")
        if place == "head":
            git(tmp_path, "commit", "-q", "-m", "x")
    for place in ("head", "index", "worktree"):
        result = secrets.run(context(tmp_path, place, "a.ini", "gone.ini"))
        assert result.ok is False and result.count == 1 and result.messages[1:] == (secrets.FIX,)
        shown[place] = result.messages[0]
    assert shown == {
        place: f"a.ini:{line}: 秘密の名前への値の代入がある(****)"
        for place, line in (("head", 2), ("index", 3), ("worktree", 4))
    }
    target.unlink()
    assert secrets.run(context(tmp_path, "worktree", "a.ini")).count == 0


def test_a_file_that_is_not_plain_text_is_still_read(tmp_path: Path) -> None:
    (tmp_path / "wide.txt").write_bytes(f"token={BODY}".encode("utf-16"))
    (tmp_path / "mixed.bin").write_bytes(b"\xff\xfe\x80\n" + f"token={BODY}".encode())
    (tmp_path / "outside").symlink_to(tmp_path / "wide.txt")
    (tmp_path / "folder").mkdir()
    result = secrets.run(context(tmp_path, "worktree", "wide.txt", "mixed.bin", "outside", "folder"))
    assert result.count == 3
    assert [message.split(": ")[0] for message in result.messages[:-1]] == ["wide.txt:1", "mixed.bin:2"]


def test_the_way_to_fix_names_every_step(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("A=1\n", encoding="utf-8")
    result = secrets.run(context(tmp_path, "worktree", ".env"))
    assert result.messages == (".env: 秘密を入れるファイルの名前なので、リポジトリに入れない", secrets.FIX)
    assert all(word in secrets.FIX for word in ("直し方", "環境変数", "リポジトリの外", "push", "無効"))
    (tmp_path / ".env").write_text("", encoding="utf-8")
    (tmp_path / "ok.txt").write_text("hello\n", encoding="utf-8")
    passed = secrets.run(context(tmp_path, "worktree", "ok.txt"))
    assert (passed.ok, passed.count, passed.messages) == (True, 1, ())


def test_no_secret_is_reported_in_this_repository() -> None:
    folders = ("src", "lab", "tests", "plugin", "ledger", ".github", ".claude")
    inside = [path for folder in folders for path in (TEMPLATE_ROOT / folder).rglob("*") if path.is_file()]
    paths = [path for path in (*TEMPLATE_ROOT.glob("*.*"), *inside) if path.is_file() and path.suffix != ".pyc"]
    names = {path.relative_to(TEMPLATE_ROOT).as_posix(): path for path in paths}
    assert [line for name, path in names.items() for line in secrets.problems(name, path.read_bytes())] == []
    assert len(names) > 100 and {"uv.lock", "README.md", "tests/test_secrets.py"} <= set(names)


@pytest.mark.parametrize("index", range(len(scenarios.SCENARIOS)))
def test_every_secret_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = scenarios.SCENARIOS[index]
    (record,) = runner.run_all((scenario,), 1, tmp_path)
    assert record.verdict == (PASSED if scenario.expected == ALLOW else GUARDED), record
