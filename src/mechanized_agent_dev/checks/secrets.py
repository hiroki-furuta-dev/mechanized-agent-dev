import math
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from mechanized_agent_dev import gitio
from mechanized_agent_dev.model import Context, Result

NAME = "secrets"
KEY_FILES = frozenset({"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"})
KEY_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
SAMPLE_SUFFIXES = (".example", ".sample", ".template")
HIDDEN = "****"
SHOWN = 4
LONG = 20
SPREAD = 3.0
RUN = 4.0
STAGES = {"index": "", "head": "HEAD"}
WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
REFERENCE = re.compile(r"[{}]|^\$|^%[sd(]")
SAMPLE = re.compile(
    r"(?i)example|sample|dummy|placeholder|change[-_]?me|your|fake|redacted|x{4}|\*{3}|\.{3}",
)
WEAK_PASSWORD = re.compile(r"(?i)pass|password|passwd|pw|pwd|secret|token|.{1,3}")
LOCAL_HOST = re.compile(
    r"(?i)localhost|127\.[0-9.]+|0\.0\.0\.0|\[.*|(?:.+\.)?example(?:\.(?:com|org|net))?|.+\.(?:invalid|test|localhost)"
)
FIX = (
    "直し方: 値をコードから消し、環境変数か、リポジトリの外のファイルへ移して、そこから読む。"
    "既に push した値は、消しても履歴に残るので、発行元で鍵を無効にして作り直す。"
    "見本のファイルは .env.example のような名前にし、本物でない値は your-api-key のような、見本と分かる形で書く"
)


@dataclass(frozen=True)
class Pattern:
    kind: str
    regex: re.Pattern[str]


def token(kind: str, body: str) -> Pattern:
    return Pattern(kind, re.compile(rf"(?<![A-Za-z0-9])(?P<value>{body})(?![A-Za-z0-9])"))


TOKENS = (
    token("AWS のアクセスキー", r"(?:AKIA|ASIA)[0-9A-Z]{16}"),
    token("GitHub のトークン", r"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,}"),
    token("Anthropic の API キー", r"sk-ant-[A-Za-z0-9_-]{16,}"),
    token("OpenAI の API キー", r"sk-(?:(?:proj|svcacct|admin)-[A-Za-z0-9_-]{16,}|[A-Za-z0-9]{40,})"),
    token("Google の API キー", r"AIza[0-9A-Za-z_-]{35}"),
    token("Slack のトークン", r"xox[abeoprs]-[A-Za-z0-9-]{10,}"),
    token("Stripe の秘密鍵", r"[rs]k_live_[A-Za-z0-9]{16,}"),
)
PRIVATE_KEY = Pattern(
    "PEM 形式の秘密鍵", re.compile(r"(?P<value>-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----)")
)
ADDRESS = Pattern(
    "URL に埋め込んだ認証情報",
    re.compile(r"""://(?P<user>[^\s/:@"'`<>\\]*):(?P<value>[^\s/@"'`<>\\]+)@(?P<host>\[|[^\s/:?#"'`<>\\),;\]]+)"""),
)
ASSIGNED = Pattern(
    "秘密の名前への値の代入",
    re.compile(
        r"(?i:api[_-]?key|secret|token|password|passwd|access[_-]?key|private[_-]?key)"
        r"(?i:[_-]?(?:access|key|base|value|prod|production|staging|live|dev|test|[0-9]+))*"
        r"""["'\]]{0,2}[ \t]*(?::[ \t]*[\w.\[\]| ]+=|:=|=>|={1,3}|:)[ \t]*"""
        r"""(?P<quote>["'`]?)(?P<value>[^\s"'`<>{}()\[\]\\,;]{20,}+)(?![(\[{<])(?P=quote)"""
    ),
)


@dataclass(frozen=True)
class Finding:
    line: int
    kind: str
    shown: str


def is_secret_file(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    if name.endswith(SAMPLE_SUFFIXES):
        return False
    return name == ".env" or name.startswith(".env.") or name in KEY_FILES or name.endswith(KEY_SUFFIXES)


def spread(value: str) -> float:
    return -sum(count / len(value) * math.log2(count / len(value)) for count in Counter(value).values())


def looks_random(value: str) -> bool:
    runs = WORD.findall(value)
    if len(value) < LONG or not runs:
        return False
    return spread(value) >= SPREAD and sum(map(len, runs)) / len(runs) <= RUN


def is_placeholder(value: str) -> bool:
    return REFERENCE.search(value) is not None or SAMPLE.search(value) is not None


def is_harmless_address(found: re.Match[str]) -> bool:
    value = found["value"]
    return (
        value == found["user"]
        or WEAK_PASSWORD.fullmatch(value) is not None
        or LOCAL_HOST.fullmatch(found["host"]) is not None
    )


def matches(text: str) -> Iterator[tuple[int, str, str]]:
    for pattern in TOKENS:
        for found in pattern.regex.finditer(text):
            if not is_placeholder(found["value"]):
                yield found.start("value"), pattern.kind, found["value"][:SHOWN] + HIDDEN
    for found in PRIVATE_KEY.regex.finditer(text):
        yield found.start("value"), PRIVATE_KEY.kind, HIDDEN
    for found in ADDRESS.regex.finditer(text):
        if not is_placeholder(found["value"]) and not is_harmless_address(found):
            yield found.start("value"), ADDRESS.kind, HIDDEN
    for found in ASSIGNED.regex.finditer(text):
        value = found["value"]
        if "://" not in value and not is_placeholder(value) and looks_random(value):
            yield found.start("value"), ASSIGNED.kind, HIDDEN


def scan(text: str) -> list[Finding]:
    places = dict[int, Finding]()
    for start, kind, shown in matches(text):
        places.setdefault(start, Finding(text.count("\n", 0, start) + 1, kind, shown))
    return [places[start] for start in sorted(places)]


def content(root: Path, path: str, after: str) -> bytes | None:
    if after in STAGES:
        return gitio.blob(root, f"{STAGES[after]}:{path}")
    target = root / path
    if target.is_symlink():
        return str(target.readlink()).encode()
    return target.read_bytes() if target.is_file() else None


def problems(path: str, data: bytes) -> list[str]:
    named = [f"{path}: 秘密を入れるファイルの名前なので、リポジトリに入れない"] if is_secret_file(path) else []
    text = data.replace(b"\0", b"").decode("utf-8", errors="replace")
    return [*named, *(f"{path}:{found.line}: {found.kind}がある({found.shown})" for found in scan(text))]


def run(context: Context) -> Result:
    messages, count = list[str](), 0
    for path in context.changed:
        data = content(context.root, path, context.after)
        if data is None:
            continue
        count += 1
        messages.extend(problems(path, data))
    if messages:
        return Result(NAME, False, count, (*messages, FIX))
    return Result(NAME, True, count)
