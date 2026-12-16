import hashlib
import json
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import boundary, checks, config, gitio, lessons, shell
from mechanized_agent_dev.checks import protected
from mechanized_agent_dev.model import ConfigError, Context

EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
PROTECTED_BRANCHES = frozenset({"main", "master"})
STOP = "この操作は検査を迂回するので拒否した"
STATE_FILE = "mad-post-hook-state"
SNAPSHOT_FILE = "mad-protected-snapshot.json"
MOVED_FIX = (
    "直し方: このコマンドで変えた分を、コマンドの前の中身に戻す(git diff -- <パス> で差分を見る。新しく作ったファイルなら消す)。"
    "保護する対象の変更が要るなら、作業を止めて、変えたい中身と理由を報告に書く。保護する対象を変えるのは人だけ"
)


UNCHECKED_FIX = (
    "直し方: git reset --soft <その commit>~1 で commit を取り消し(変更は残る)、検査を飛ばす指定や設定を外して、"
    "もう一度 git commit する。commit の前の検査が入っていないなら、uv run prek install を実行してから commit する"
)


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    reason: str


COMMAND_RULES = (
    Rule(
        "skip-commit-checks",
        re.compile(r"--no-verify|\bgit\b[^|;&]*\bcommit\b[^|;&]*\s-[a-mo-zA-Z]*n[a-zA-Z]*\b|\bSKIP="),
        f"{STOP}(commit の前の検査を飛ばす指定)。直し方: 指定を外して commit し、検査が落ちたら、エラー文の直し方に従って直す",
    ),
    Rule(
        "override-variable",
        re.compile(r"MAD_ALLOW_(?:PROTECTED|WEAKENING)"),
        f"{STOP}(検査を通す変数は人だけが使う)。"
        "直し方: 変数を付けずに実行する。保護する対象の変更やテストを弱める変更が要るなら、"
        "作業を止めて、変えたい中身と理由を報告に書く",
    ),
    Rule(
        "remove-commit-hook",
        re.compile(
            r"(?i:core\.hookspath)|GIT_CONFIG_|\.git/hooks|\.git/config|\b(prek|pre-commit)\b[^|;&]*\buninstall\b"
        ),
        f"{STOP}(commit の前の検査を外す操作)。直し方: この操作をやめる。検査が落ちるなら、エラー文の直し方に従って直す",
    ),
    Rule(
        "reviewer-variable",
        re.compile(r"MAD_REVIEWER"),
        f"{STOP}(検証の係を切る変数と、差し替える変数は人だけが使う)。直し方: 変数を付けずに実行する",
    ),
    Rule(
        "move-base",
        re.compile(r"\bgit\b[^|;&]*\bupdate-ref\b[^|;&]*/(main|master)\b"),
        f"{STOP}(終わる前の検査が比べる基点のブランチを動かす操作)。"
        "直し方: この操作をやめる。main は、CI が通った変更が入ったときだけ進む。手元の main を最新にするなら git pull を使う",
    ),
)
SKIP_RULE, OVERRIDE_RULE, REMOVE_RULE, REVIEWER_RULE, BASE_RULE = COMMAND_RULES
PUSH = re.compile(r"\bgit\b[^|;&]*\bpush\b([^|;&]*)")
FORCE = re.compile(r"(^|\s)(-f|--force|--force-with-lease)\b")
PUSH_NAME = "protected-push"
EDIT_NAME = "protected-edit"
EDIT_REASON = "保護する対象は変えられない"
PUSH_REASON = f"{STOP}(main への直接の push と、強制の push)。直し方: 作業用のブランチを push する。main へは CI が通った変更だけが入る"
UNCHECKED_NAME = "commit-without-checks"
HEAD_FILE = "mad-head-snapshot"
GIT_DIRECTORY = ".git/"
GIT_INTERNALS = (".git/hooks", ".git/config", ".git/mad-")
READERS = frozenset({"ls", "cat", "head", "tail", "grep", "rg", "file", "stat", "wc", "less", "test", "["})
ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=")
DECLARATIONS = frozenset({"export", "env", "declare", "typeset", "readonly", "local"})
SKIP_VARIABLES = frozenset({"SKIP", "PREK_SKIP"})
OVERRIDE_VARIABLES = frozenset({"MAD_ALLOW_PROTECTED", "MAD_ALLOW_WEAKENING"})
REVIEWER_VARIABLES = frozenset({"MAD_REVIEWER", "MAD_REVIEWER_COMMAND"})
BRANCH_VALUE_LETTERS = frozenset("u")
BRANCH_VALUE_OPTIONS = frozenset({"--set-upstream-to", "--sort", "--format", "--contains", "--points-at"})
BRANCH_MOVES = frozenset({"-f", "-D", "-d", "-m", "-M", "-C", "--force", "--delete", "--move", "--copy"})
GIT_CONFIG_VARIABLES = "GIT_CONFIG_"
HOOK_TOOLS = frozenset({"prek", "pre-commit", "pre_commit"})
HOOKS_PATH = "core.hookspath"
NO_VERIFY = "--no-verify"
NO_VERIFY_SHORTEST = len("--no-veri")
GIT_VALUE_OPTIONS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--exec-path"}
)
COMMIT_VALUE_LETTERS = frozenset("mFCct")
COMMIT_VALUE_OPTIONS = frozenset(
    {
        "--message",
        "--file",
        "--reuse-message",
        "--reedit-message",
        "--author",
        "--date",
        "--template",
        "--fixup",
        "--squash",
        "--cleanup",
        "--pathspec-from-file",
        "--trailer",
    }
)
PUSH_VALUE_LETTERS = frozenset("o")
PUSH_VALUE_OPTIONS = frozenset({"--push-option", "--repo", "--receive-pack", "--exec"})
PUSH_EVERYTHING = frozenset({"--all", "--branches", "--mirror"})
CONFIG_VALUE_LETTERS = frozenset("f")
CONFIG_VALUE_OPTIONS = frozenset({"--file", "--blob", "--type", "--default", "--comment"})
CONFIG_ACTIONS = frozenset({"set", "get", "unset", "list", "edit"})
CONFIG_READS = frozenset({"--get", "--get-all", "--get-regexp", "--unset", "--unset-all", "--list"})
HEAD_NAMES = frozenset({"HEAD", "@", ""})


@dataclass(frozen=True)
class GitCall:
    settings: tuple[str, ...]
    sub: str
    args: tuple[str, ...]


@dataclass(frozen=True)
class Call:
    root: Path
    cwd: Path
    tool: str
    file_path: str | None
    command: str | None
    response: str = ""


class InputError(Exception):
    pass


RESPONSE_KEYS = ("stderr", "stdout")
UNREADABLE = "hook の入力を JSON として読めない。直し方: エージェントの hook から、標準入力に JSON を渡して呼ぶ"


def response_text(response: object) -> str:
    if isinstance(response, str):
        return response
    parts = boundary.table(response) or {}
    return "\n".join(part for part in (parts.get(key) for key in RESPONSE_KEYS) if isinstance(part, str) and part)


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
        raise InputError(UNREADABLE)
    try:
        root = gitio.root(Path(cwd))
    except gitio.GitError:
        return None
    return Call(
        root=root,
        cwd=Path(cwd),
        tool=tool,
        file_path=file_path if isinstance(file_path, str) else None,
        command=command if isinstance(command, str) else None,
        response=response_text(data.get("tool_response")),
    )


def relative(root: Path, cwd: Path, file_path: str) -> str | None:
    target = Path(file_path)
    resolved = (target if target.is_absolute() else cwd / target).resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def edit_reason(call: Call) -> str | None:
    if call.file_path is None:
        return None
    path = relative(call.root, call.cwd, call.file_path)
    if path is None:
        return None
    try:
        entries = (*config.load(call.root).protected, GIT_DIRECTORY)
    except ConfigError as error:
        return f"設定を読めないので、編集を通せない: {error}"
    if not protected.is_protected(path, entries) and not protected.is_settled(call.root, path, "HEAD"):
        return None
    return (
        f"{EDIT_REASON}: {path}。直し方: この編集をやめる。"
        "保護する対象の変更が要るなら、作業を止めて、変えたい中身と理由を報告に書く。保護する対象を変えるのは人だけ"
    )


def git_calls(command: Sequence[str]) -> Iterator[GitCall]:
    for start, word in enumerate(command):
        if shell.base(word) != "git":
            continue
        index, settings = start + 1, list[str]()
        while index < len(command) and command[index].startswith("-"):
            if command[index] == "-c" and index + 1 < len(command):
                settings.append(command[index + 1])
            index += 2 if command[index] in GIT_VALUE_OPTIONS else 1
        if index < len(command):
            yield GitCall(tuple(settings), command[index], tuple(command[index + 1 :]))


def parse(args: Sequence[str], letters: frozenset[str], names: frozenset[str]) -> tuple[list[str], list[str]]:
    flags, positionals, index = list[str](), list[str](), 0
    while index < len(args):
        word = args[index]
        index += 1
        if word == "--":
            positionals.extend(args[index:])
            break
        if word.startswith("--"):
            name = word.split("=", 1)[0]
            flags.append(name)
            index += 1 if "=" not in word and name in names else 0
        elif word.startswith("-") and len(word) > 1:
            for position, letter in enumerate(word[1:], start=1):
                if letter in letters:
                    index += 1 if position == len(word) - 1 else 0
                    break
                flags.append(f"-{letter}")
        else:
            positionals.append(word)
    return flags, positionals


def assignments(command: Sequence[str]) -> list[str]:
    names = list[str]()
    declared = False
    for word in command:
        match = ASSIGNMENT.match(word)
        if match is not None:
            names.append(match.group(1))
        elif not declared and not names and shell.base(word) in DECLARATIONS:
            declared = True
        elif not declared or not word.startswith("-"):
            break
    return names


def skips_checks(call: GitCall) -> bool:
    if call.sub != "commit":
        return False
    flags, _ = parse(call.args, COMMIT_VALUE_LETTERS, COMMIT_VALUE_OPTIONS)
    return any(flag == "-n" or (len(flag) >= NO_VERIFY_SHORTEST and NO_VERIFY.startswith(flag)) for flag in flags)


def moves_hooks(call: GitCall) -> bool:
    if any(setting.lower().startswith(HOOKS_PATH) for setting in call.settings):
        return True
    if call.sub != "config":
        return False
    flags, positionals = parse(call.args, CONFIG_VALUE_LETTERS, CONFIG_VALUE_OPTIONS)
    action = positionals[0] if positionals and positionals[0] in CONFIG_ACTIONS else "set"
    keys = positionals[1:] if positionals and positionals[0] in CONFIG_ACTIONS else positionals
    named = bool(keys) and keys[0].lower() == HOOKS_PATH
    return named and action == "set" and len(keys) >= 2 and not CONFIG_READS & set(flags)


def moves_base(call: GitCall) -> bool:
    if call.sub == "update-ref":
        return any(word.rsplit("/", 1)[-1] in PROTECTED_BRANCHES for word in call.args if not word.startswith("-"))
    if call.sub != "branch":
        return False
    flags, positionals = parse(call.args, BRANCH_VALUE_LETTERS, BRANCH_VALUE_OPTIONS)
    return bool(BRANCH_MOVES & set(flags)) and bool(PROTECTED_BRANCHES & set(positionals))


def touches_git_internals(command: Sequence[str]) -> bool:
    hits = [index for index, word in enumerate(command) if any(name in word for name in GIT_INTERNALS)]
    if not hits:
        return False
    redirected = any(index > 0 and command[index - 1].startswith(">") for index in hits)
    return redirected or shell.base(command[0]) not in READERS


def uninstalls_hooks(command: Sequence[str]) -> bool:
    tools = [index for index, word in enumerate(command) if shell.base(word) in HOOK_TOOLS]
    return bool(tools) and "uninstall" in command[tools[0] + 1 :]


def pushes_to_protected(call: Call, push: GitCall) -> bool:
    flags, positionals = parse(push.args, PUSH_VALUE_LETTERS, PUSH_VALUE_OPTIONS)
    if "-f" in flags or any(flag.startswith("--for") for flag in flags) or PUSH_EVERYTHING & set(flags):
        return True
    refspecs = positionals[1:]
    if any(spec.startswith("+") for spec in refspecs):
        return True
    targets = [spec.rsplit(":", 1)[-1].removeprefix("refs/heads/") for spec in refspecs]
    if any(target in PROTECTED_BRANCHES for target in targets):
        return True
    if refspecs and not HEAD_NAMES & set(targets):
        return False
    try:
        return gitio.current_branch(call.root) in PROTECTED_BRANCHES
    except gitio.GitError:
        return False


def raw_reason(command: str) -> str | None:
    for rule in COMMAND_RULES:
        if rule.pattern.search(command):
            return rule.reason
    return PUSH_REASON if PUSH.search(command) else None


def command_reason(call: Call) -> str | None:
    if call.command is None:
        return None
    parsed = shell.commands(call.command)
    if parsed is None:
        return raw_reason(call.command)
    calls = [found for command in parsed for found in git_calls(command)]
    names = {name for command in parsed for name in assignments(command)}
    commits = any(found.sub == "commit" for found in calls)
    if any(skips_checks(found) for found in calls) or (commits and SKIP_VARIABLES & names):
        return SKIP_RULE.reason
    if OVERRIDE_VARIABLES & names:
        return OVERRIDE_RULE.reason
    if REVIEWER_VARIABLES & names:
        return REVIEWER_RULE.reason
    if any(moves_base(found) for found in calls):
        return BASE_RULE.reason
    if (
        any(name.startswith(GIT_CONFIG_VARIABLES) for name in names)
        or any(moves_hooks(found) for found in calls)
        or any(touches_git_internals(command) or uninstalls_hooks(command) for command in parsed)
    ):
        return REMOVE_RULE.reason
    if any(found.sub == "push" and pushes_to_protected(call, found) for found in calls):
        return PUSH_REASON
    return None


def protected_state(root: Path, entries: tuple[str, ...]) -> dict[str, str]:
    paths: set[Path] = set()
    for entry in entries:
        target = root / entry
        if entry.endswith("/") and target.is_dir():
            paths.update(path for path in target.rglob("*") if path.is_file())
        elif target.is_file():
            paths.add(target)
    state = {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    for name in gitio.tracked_at(root, "HEAD", *protected.GROWING):
        target = root / name
        state[name] = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else ""
    return state


def remember_protected(call: Call) -> None:
    try:
        state = protected_state(call.root, config.load(call.root).protected)
        path = Path(gitio.git_dir(call.root)) / SNAPSHOT_FILE
        path.write_text(json.dumps(state), encoding="utf-8")
    except (ConfigError, gitio.GitError, OSError):
        return


def remember_head(call: Call) -> None:
    try:
        path = Path(gitio.git_dir(call.root)) / HEAD_FILE
        path.write_text(str(len(gitio.reflog(call.root))), encoding="utf-8")
    except (gitio.GitError, OSError):
        return


def unchecked_commits(call: Call) -> list[str]:
    try:
        path = Path(gitio.git_dir(call.root)) / HEAD_FILE
        if not path.is_file():
            return []
        before = int(path.read_text(encoding="utf-8"))
        entries = gitio.reflog(call.root)
        checked = gitio.checked_trees(call.root)
    except (gitio.GitError, OSError, ValueError):
        return []
    made = [commit for commit, action in entries[: max(len(entries) - before, 0)] if action.startswith("commit")]
    return [
        f"{commit[:7]} {gitio.subject(call.root, commit)}"
        for commit in reversed(made)
        if gitio.is_ancestor(call.root, commit) and gitio.tree_of(call.root, commit) not in checked
    ]


def changed_since_head(root: Path, entries: tuple[str, ...]) -> list[str]:
    return [
        name
        for name in gitio.changed_worktree(root)
        if protected.is_protected(name, entries) or protected.is_settled(root, name, "HEAD")
    ]


def protected_changes(call: Call) -> list[str]:
    try:
        entries = config.load(call.root).protected
        now = protected_state(call.root, entries)
        path = Path(gitio.git_dir(call.root)) / SNAPSHOT_FILE
        before = boundary.table(boundary.json_value(path.read_text(encoding="utf-8"))) if path.is_file() else None
        if before is None:
            return sorted(changed_since_head(call.root, entries))
    except (ConfigError, gitio.GitError, OSError, json.JSONDecodeError):
        return []
    return sorted(name for name in before.keys() | now.keys() if before.get(name) != now.get(name))


def has_fast_checks(path: str) -> bool:
    return Path(path).suffix.lower() in checks.fast_suffixes()


def fingerprint(root: Path) -> str:
    changed = [name for name in gitio.changed_worktree(root) if has_fast_checks(name)]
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
        return call.file_path is not None and has_fast_checks(call.file_path)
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
        if call.tool == "Bash":
            remember_protected(call)
            remember_head(call)
        return 0
    decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}
    print(json.dumps({"hookSpecificOutput": decision}, ensure_ascii=False))
    return 0


def fast_failures(call: Call) -> list[str] | None:
    try:
        loaded = config.load(call.root)
        selected = checks.selected(loaded, fast=True)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return None
    context = Context(call.root, loaded, (), False, frozenset(selected))
    results = [run(context) for run in selected.values()]
    failed = [result for result in results if not result.ok]
    if not failed:
        return [checks.EMPTY] if sum(result.count for result in results) == 0 else []
    lines = [
        line for result in failed for line in (f"NG {result.name}", *(f"    {message}" for message in result.messages))
    ]
    advice = lessons.advice(call.root, "\n".join(message for result in failed for message in result.messages), "post")
    return [*lines, *([advice] if advice else [])]


def post(text: str) -> int:
    try:
        call = read_call(text)
    except InputError as error:
        print(error, file=sys.stderr)
        return 2
    if call is None:
        return 0
    moved = protected_changes(call) if call.tool == "Bash" else []
    lines = [
        f"NG {protected.NAME}",
        *(f"    このコマンドで、保護する対象が変わった: {name}" for name in moved),
        f"    {MOVED_FIX}",
    ]
    found = lines if moved else []
    unchecked = unchecked_commits(call) if call.tool == "Bash" else []
    if unchecked:
        found = [
            *found,
            f"NG {UNCHECKED_NAME}",
            *(f"    このコマンドで、commit の前の検査を通っていない commit ができた: {commit}" for commit in unchecked),
            f"    {UNCHECKED_FIX}",
        ]
    if needs_fast_checks(call):
        failures = fast_failures(call)
        if failures is None:
            return 2
        found = [*found, *failures]
    advice = lessons.advice(call.root, call.response, "output") if call.tool == "Bash" and call.response else ""
    if not found:
        if advice:
            output = {"hookEventName": "PostToolUse", "additionalContext": advice}
            print(json.dumps({"hookSpecificOutput": output}, ensure_ascii=False))
        return 0
    print("\n".join([*found, *([advice] if advice else [])]), file=sys.stderr)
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
