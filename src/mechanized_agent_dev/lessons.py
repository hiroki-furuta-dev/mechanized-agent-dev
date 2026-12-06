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
    if pattern.search(""):
        return "pattern が空の文言にも合う(どの失敗にも出てしまう)。失敗の文言に固有の語を入れる"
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


def match(root: Path, text: str) -> list[Lesson]:
    lessons = [found for _, found in read(root) if isinstance(found, Lesson)]
    return [lesson for lesson in lessons if lesson.pattern.search(text)][:LIMIT]


def render(lessons: list[Lesson]) -> str:
    return "\n".join(f"この失敗に合う教訓({DIRECTORY}{lesson.name}.md):\n{lesson.body}" for lesson in lessons)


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
