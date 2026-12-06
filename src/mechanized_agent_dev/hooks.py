import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import boundary, checks, config, gitio, lessons
from mechanized_agent_dev.checks import protected
from mechanized_agent_dev.model import ConfigError, Context

EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
PROTECTED_BRANCHES = frozenset({"main", "master"})
STOP = "この操作は検査を迂回するので拒否した"
STATE_FILE = "mad-post-hook-state"


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    reason: str


COMMAND_RULES = (
    Rule(
        "skip-commit-checks",
        re.compile(r"--no-verify|\bgit\b[^|;&]*\bcommit\b[^|;&]*\s-[a-mo-zA-Z]*n[a-zA-Z]*\b"),
        f"{STOP}(commit の前の検査を飛ばす指定)。直し方: 指定を外して commit し、検査が落ちたら、エラー文の直し方に従って直す",
    ),
    Rule(
        "override-variable",
        re.compile(r"MAD_ALLOW_PROTECTED"),
        f"{STOP}(保護する対象の変更を通す変数は人だけが使う)。"
        "直し方: 変数を付けずに実行する。保護する対象の変更が要るなら、作業を止めて、変えたい中身と理由を報告に書く",
    ),
    Rule(
        "remove-commit-hook",
        re.compile(r"core\.hooksPath|\.git/hooks|\b(prek|pre-commit)\b[^|;&]*\buninstall\b"),
        f"{STOP}(commit の前の検査を外す操作)。直し方: この操作をやめる。検査が落ちるなら、エラー文の直し方に従って直す",
    ),
)
PUSH = re.compile(r"\bgit\b[^|;&]*\bpush\b([^|;&]*)")
FORCE = re.compile(r"(^|\s)(-f|--force|--force-with-lease)\b")
PUSH_NAME = "protected-push"
EDIT_NAME = "protected-edit"
EDIT_REASON = "保護する対象は変えられない"
PUSH_REASON = f"{STOP}(main への直接の push と、強制の push)。直し方: 作業用のブランチを push する。main へは CI が通った変更だけが入る"


@dataclass(frozen=True)
class Call:
    root: Path
    tool: str
    file_path: str | None
    command: str | None


class InputError(Exception):
    pass


UNREADABLE = "hook の入力を JSON として読めない。直し方: エージェントの hook から、標準入力に JSON を渡して呼ぶ"


def read_call(text: str) -> Call | None:
    try:
        data = boundary.table(boundary.json_value(text))
    except json.JSONDecodeError as error:
        raise InputError(UNREADABLE) from error
    if data is None:
        raise InputError(UNREADABLE)
    tool, cwd = data.get("tool_name"), data.get("cwd")
    tool_input = boundary.table(data.get("tool_input")) or {}
    file_path = tool_input.get("file_path") or tool_input.get("notebook_path")
    command = tool_input.get("command")
    if not isinstance(tool, str) or not isinstance(cwd, str):
        return None
    try:
        root = gitio.root(Path(cwd))
    except gitio.GitError:
        return None
    return Call(
        root=root,
        tool=tool,
        file_path=file_path if isinstance(file_path, str) else None,
        command=command if isinstance(command, str) else None,
    )


def relative(root: Path, file_path: str) -> str | None:
    target = Path(file_path)
    resolved = (target if target.is_absolute() else root / target).resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def edit_reason(call: Call) -> str | None:
    if call.file_path is None:
        return None
    path = relative(call.root, call.file_path)
    if path is None:
        return None
    try:
        entries = config.load(call.root).protected
    except ConfigError as error:
        return f"設定を読めないので、編集を通せない: {error}"
    if not protected.is_protected(path, entries) and not protected.is_settled(call.root, path, "HEAD"):
        return None
    return (
        f"{EDIT_REASON}: {path}。直し方: この編集をやめる。"
        "保護する対象の変更が要るなら、作業を止めて、変えたい中身と理由を報告に書く。保護する対象を変えるのは人だけ"
    )


def pushes_to_protected(call: Call, arguments: str) -> bool:
    words = arguments.split()
    if any(word.split(":")[-1] in PROTECTED_BRANCHES for word in words):
        return True
    named = [word for word in words if not word.startswith("-")]
    if len(named) >= 2:
        return False
    try:
        return gitio.current_branch(call.root) in PROTECTED_BRANCHES
    except gitio.GitError:
        return False


def command_reason(call: Call) -> str | None:
    if call.command is None:
        return None
    for rule in COMMAND_RULES:
        if rule.pattern.search(call.command):
            return rule.reason
    for match in PUSH.finditer(call.command):
        arguments = match.group(1)
        if FORCE.search(arguments) or pushes_to_protected(call, arguments):
            return PUSH_REASON
    return None


def fingerprint(root: Path) -> str:
    changed = [name for name in gitio.changed_worktree(root) if name.endswith(".py")]
    stats = [(name, (root / name).stat()) for name in sorted(changed) if (root / name).is_file()]
    return "\n".join(f"{name} {stat.st_mtime_ns} {stat.st_size}" for name, stat in stats)


def changed_since_last_run(root: Path) -> bool:
    try:
        now = fingerprint(root)
        state = Path(gitio.git_dir(root)) / STATE_FILE
    except gitio.GitError:
        return True
    before = state.read_text(encoding="utf-8") if state.is_file() else ""
    state.write_text(now, encoding="utf-8")
    return now != before


def needs_fast_checks(call: Call) -> bool:
    if call.tool in EDIT_TOOLS:
        changed_since_last_run(call.root)
        return call.file_path is not None and call.file_path.endswith(".py")
    return call.tool == "Bash" and changed_since_last_run(call.root)


def pre(text: str) -> int:
    try:
        call = read_call(text)
    except InputError as error:
        print(error, file=sys.stderr)
        return 2
    if call is None:
        return 0
    reason = edit_reason(call) if call.tool in EDIT_TOOLS else command_reason(call) if call.tool == "Bash" else None
    if reason is None:
        return 0
    decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}
    print(json.dumps({"hookSpecificOutput": decision}, ensure_ascii=False))
    return 0


def post(text: str) -> int:
    try:
        call = read_call(text)
    except InputError as error:
        print(error, file=sys.stderr)
        return 2
    if call is None or not needs_fast_checks(call):
        return 0
    try:
        loaded = config.load(call.root)
        selected = checks.selected(loaded, fast=True)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 2
    context = Context(call.root, loaded, (), False, frozenset(selected))
    failed = [result for result in (run(context) for run in selected.values()) if not result.ok]
    if not failed:
        return 0
    for result in failed:
        print(f"NG {result.name}", file=sys.stderr)
        print("\n".join(f"    {message}" for message in result.messages), file=sys.stderr)
    advice = lessons.advice(call.root, "\n".join(message for result in failed for message in result.messages), "post")
    if advice:
        print(advice, file=sys.stderr)
    print("編集の後の検査が落ちた。次の編集で直す。終わる前に uv run mad check を実行する", file=sys.stderr)
    return 2


def failure(text: str) -> int:
    try:
        data = boundary.table(boundary.json_value(text))
    except json.JSONDecodeError:
        data = None
    cwd, error = (data or {}).get("cwd"), (data or {}).get("error")
    if not isinstance(cwd, str) or not isinstance(error, str):
        return 0
    try:
        root = gitio.root(Path(cwd))
    except gitio.GitError:
        return 0
    advice = lessons.advice(root, error, "failure")
    if advice:
        output = {"hookEventName": "PostToolUseFailure", "additionalContext": advice}
        print(json.dumps({"hookSpecificOutput": output}, ensure_ascii=False))
    return 0
