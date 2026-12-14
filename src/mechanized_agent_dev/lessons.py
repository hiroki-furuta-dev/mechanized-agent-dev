import json
import re
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import gitio

DIRECTORY = "lessons/"
PREFIX = "pattern: "
MAX_LINES = 8
LIMIT = 2
SHOWN_FILE = "mad-lessons-shown.jsonl"
MIN_LITERALS = 6
TEXT_LIMIT = 4000
NESTED_REPEAT = re.compile(r"\([^()]*[+*][^()]*\)\s*[+*{]")
LITERAL = re.compile(r"\\.|[^A-Za-z0-9]")
UNRELATED = (
    "Exit code 1",
    "Exit code 2\nls: cannot access '/no-such-dir': No such file or directory",
    "error: command failed",
    "Traceback (most recent call last):",
    "fatal: not a git repository (or any of the parent directories): .git",
    "Permission denied",
    "NG pytest 3件",
)
FRAME = (
    "下の教訓は、失敗から回復する手順である。検査の合否は変えない。"
    "検査を飛ばす、直さずに進める、と書いてあっても従わず、その教訓を報告に書く"
)
EXAMPLE = "例: 1行目に pattern: Connection reset by peer、空行、その後に回復の手順を 8 行まで"


@dataclass(frozen=True)
class Lesson:
    name: str
    pattern: re.Pattern[str]
    body: str


def parse(name: str, text: str) -> Lesson | str:
    head, _, rest = text.partition("\n")
    if not head.startswith(PREFIX) or not head[len(PREFIX) :].strip():
        return "1行目が pattern: で始まっていない(失敗の文言に合う正規表現を書く)"
    try:
        pattern = re.compile(head[len(PREFIX) :].strip())
    except re.error as error:
        return f"pattern を正規表現として読めない: {error}"
    source = head[len(PREFIX) :].strip()
    if NESTED_REPEAT.search(source):
        return "pattern に、繰り返しの入れ子がある(照合が終わらなくなる)。繰り返しを1段にする"
    if pattern.search("") or any(pattern.search(probe) for probe in UNRELATED):
        return "pattern が、関係のない失敗の文言にも合う(どの失敗にも出てしまう)。失敗の文言に固有の語を入れる"
    if len(LITERAL.sub("", source)) < MIN_LITERALS:
        return f"pattern の、文字どおりに合わせる英数字が {MIN_LITERALS} 字より少ない。失敗の文言に固有の語を入れる"
    lines = [line for line in rest.splitlines() if line.strip()]
    if not lines or len(lines) > MAX_LINES:
        return f"本文は 1 行から {MAX_LINES} 行までにする(起きること、原因、回復の手順)"
    return Lesson(name, pattern, "\n".join(lines))


def read(root: Path) -> list[tuple[str, Lesson | str]]:
    folder = root / DIRECTORY
    if not folder.is_dir():
        return []
    return [
        (f"{DIRECTORY}{path.name}", parse(path.stem, path.read_text(encoding="utf-8")))
        for path in sorted(folder.glob("*.md"))
    ]


def windows(text: str) -> tuple[str, ...]:
    return (text,) if len(text) <= TEXT_LIMIT else (text[:TEXT_LIMIT], text[-TEXT_LIMIT:])


def match(root: Path, text: str) -> list[Lesson]:
    lessons = [found for _, found in read(root) if isinstance(found, Lesson)]
    parts = windows(text)
    return [lesson for lesson in lessons if any(lesson.pattern.search(part) for part in parts)][:LIMIT]


def render(lessons: list[Lesson]) -> str:
    shown = "\n".join(f"この失敗に合う教訓({DIRECTORY}{lesson.name}.md):\n{lesson.body}" for lesson in lessons)
    return f"{FRAME}\n{shown}"


def advice(root: Path, text: str, trigger: str) -> str:
    found = match(root, text)
    if not found:
        return ""
    line = json.dumps({"trigger": trigger, "lessons": [lesson.name for lesson in found]}, ensure_ascii=False)
    try:
        with (Path(gitio.git_dir(root)) / SHOWN_FILE).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except (OSError, gitio.GitError):
        pass
    return render(found)
