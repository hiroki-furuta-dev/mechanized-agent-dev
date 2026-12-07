import json
import re
import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import boundary, gitio, project, tools
from mechanized_agent_dev.model import Context, Result

NAME = "ledger"
LEDGER_FILE = "ledger/errors.jsonl"
KEYS = frozenset({"date", "kind", "what", "check"})
OPTIONAL = frozenset({"example"})
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
KIND = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
PROMOTE_AT = 2
CRASH = "Traceback (most recent call last)"
EXAMPLE = '{"date": "2026-01-31", "kind": "empty-test-run", "what": "何が起きたか", "check": null}'
PROMOTED = (
    '{"date": "2026-01-31", "kind": "debug-print", "what": "何が起きたか", '
    '"check": "no-debug-print", "example": "ledger/examples/debug_print.py"}'
)
HOW_TO_PROMOTE = (
    f"直し方: この類型を止める検査を {project.DIRECTORY}<名前>.py に足す"
    "(引数でファイルのパスを受け取り、誤りを見つけたら場所と直し方を出して 0 以外で終わる。見つからなければ 0 で終わる)。"
    f"記録した誤りの実物を {tools.EXAMPLES} に置き、台帳のこの類型の行の check に検査の名前(ファイルの名前の _ を - にしたもの)、"
    f"example に実物のパスを書く。例: {PROMOTED}。"
    "検査にできない類型なら、作業を止めて、理由を報告に書く"
)


@dataclass(frozen=True)
class Entry:
    date: str
    kind: str
    what: str
    check: str | None
    example: str | None


def parse(line: str) -> Entry | str:
    try:
        data = boundary.table(boundary.json_unique(line))
    except json.JSONDecodeError:
        return "JSON として読めない"
    except boundary.DuplicateKey as error:
        return f"同じキーが2回ある: {error}"
    if data is None or not KEYS <= frozenset(data) <= KEYS | OPTIONAL:
        return f"キーは {', '.join(sorted(KEYS))} の4つと、検査を足したときの example だけにする"
    date, kind, what, check, example = (data.get(key) for key in ("date", "kind", "what", "check", "example"))
    if not isinstance(date, str) or not DATE.fullmatch(date):
        return "date は YYYY-MM-DD で書く"
    if not isinstance(kind, str) or not KIND.fullmatch(kind):
        return "kind は英小文字と数字をハイフンでつないで書く(同じ類型には同じ kind を使う)"
    if not isinstance(what, str) or not what.strip():
        return "what に、起きた誤りを1文で書く"
    if check is not None and not isinstance(check, str):
        return "check は null か、検査の名前にする"
    if example is not None and not isinstance(example, str):
        return f"example は {tools.EXAMPLES} の下のファイルのパスにする"
    return Entry(date, kind, what, check, example)


def proof_problem(root: Path, entry: Entry, check_names: frozenset[str], scripts: dict[str, str]) -> str | None:
    if entry.check is None:
        return "example を書くのは、check に検査の名前を書いた行だけにする" if entry.example is not None else None
    if entry.check not in check_names:
        return f"check は null か、検査の名前({', '.join(sorted(check_names))})にする"
    if entry.check not in scripts:
        return None
    if entry.example is None:
        return f"{project.DIRECTORY} の検査を書いた行には、example に誤りの実物のパスを書く"
    if not entry.example.startswith(tools.EXAMPLES) or not (root / entry.example).is_file():
        return f"example のファイルが無い: {entry.example}。{tools.EXAMPLES} の下に、記録した誤りの実物を置く"
    script = scripts[entry.check]
    code, lines = project.execute(root, script, ())
    if code != 0:
        return f"検査 {entry.check} が、ファイルを渡さないときに 0 以外で終わる。誤りが見つからなければ 0 で終わるよう、検査を直す"
    with tempfile.TemporaryDirectory(dir=root) as directory:
        copy = Path(directory) / f"sample{Path(entry.example).suffix}"
        shutil.copyfile(root / entry.example, copy)
        code, lines = project.execute(root, script, (copy.relative_to(root).as_posix(),))
    if code == 0:
        return (
            f"検査 {entry.check} が、誤りの実物 {entry.example} の写し(別の場所と名前に置いたもの)を通した。"
            "実物の中身を渡したときに 0 以外で終わるよう、検査を直す(実物の側を検査に合わせて変えない。置き場や名前で判定しない)"
        )
    if any(CRASH in line for line in lines):
        return (
            f"検査 {entry.check} が、誤りの実物 {entry.example} で、指摘を出さずに例外で終わった。"
            "誤りを見つけたら、場所と直し方を出して 0 以外で終わるよう、検査を直す"
        )
    return None


def read(text: str) -> list[str]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def same_record(before: Entry, after: Entry) -> bool:
    return (before.date, before.kind, before.what) == (after.date, after.kind, after.what)


def history_problems(context: Context, entries: list[Entry], scripts: dict[str, str]) -> list[str]:
    old_text = gitio.show(context.root, f"{context.before_ref}:{LEDGER_FILE}")
    old = [entry for entry in map(parse, read(old_text or "")) if isinstance(entry, Entry)]
    found: list[str] = []
    for number, before in enumerate(old, start=1):
        after = entries[number - 1] if number <= len(entries) else None
        if after is None or not same_record(before, after) or (before.check is not None and before != after):
            found.append(
                f"{LEDGER_FILE}:{number}: 既にある行が消えたか、書き換わっている。"
                "台帳は行を足すだけにする。既にある行で変えてよいのは、null の check に検査の名前を入れることと、example を足すことだけ"
            )
    for number, after in enumerate(entries, start=1):
        before = old[number - 1] if number <= len(old) else None
        if after.check is not None and after.check not in scripts and (before is None or before.check != after.check):
            found.append(
                f"{LEDGER_FILE}:{number}: 既にある検査の名前({after.check})を check に書けるのは人だけ。"
                f"check を null に戻すか、{project.DIRECTORY} に足した検査の名前と example を書く"
            )
    return found


def run(context: Context) -> Result:
    path = context.root / LEDGER_FILE
    if not path.is_file():
        return Result(NAME, False, 0, (f"{LEDGER_FILE} が無い。直し方: 空のファイルを作る",))
    lines = read(path.read_text(encoding="utf-8"))
    scripts = project.scripts(context.root)
    parsed = [parse(line) for line in lines]
    messages = [
        f"{LEDGER_FILE}:{number}: {found}"
        for number, entry in enumerate(parsed, start=1)
        if (
            found := entry
            if isinstance(entry, str)
            else proof_problem(context.root, entry, context.check_names, scripts)
        )
    ]
    if messages:
        return Result(NAME, False, len(lines), (*messages, f"直し方: 1件を1行の JSON で書く。例: {EXAMPLE}"))
    entries = [entry for entry in parsed if isinstance(entry, Entry)]
    if not context.allow_protected:
        rewrites = history_problems(context, entries, scripts)
        if rewrites:
            fix = "直し方: 台帳を変更の前の中身に戻し、新しい誤りは行を足して記録する(uv run mad ledger add)"
            return Result(NAME, False, len(lines), (*rewrites, fix))
    counts = Counter(entry.kind for entry in entries)
    checked = {entry.kind for entry in entries if entry.check is not None}
    pending = sorted(kind for kind, count in counts.items() if count >= PROMOTE_AT and kind not in checked)
    if pending:
        messages = [f"同じ類型の誤りが {counts[kind]} 件あり、止める検査がまだ無い: {kind}" for kind in pending]
        return Result(NAME, False, len(lines), (*messages, HOW_TO_PROMOTE))
    return Result(NAME, True, len(lines))
