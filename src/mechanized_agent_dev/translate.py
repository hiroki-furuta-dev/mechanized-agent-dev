import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mechanized_agent_dev import agents, boundary, gitio

EDIT = "Edit"
WRITE = "Write"
BASH = "Bash"
PATCH_TOOL = "apply_patch"
PATCH_KEYS = ("command", "patch", "input")
PATCHED = re.compile(r"^[^\S\n]*\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", re.MULTILINE)
ANTIGRAVITY_TOOLS = {"run_command": BASH, "write_file": WRITE, "edit_file": EDIT}
UNREADABLE = "hook の入力を JSON として読めない。直し方: エージェントの hook から、標準入力に JSON を渡して呼ぶ"
NO_TARGET = "が変えるものを読めないので、保護する対象かを確かめられない。直し方: 変えるファイルのパスか、実行するコマンドを書いて、もう一度呼ぶ"


class InputError(Exception):
    pass


@dataclass(frozen=True)
class Given:
    tool: str
    cwd: str
    paths: tuple[str, ...] = ()
    command: str | None = None
    response: object = None


def read_table(text: str) -> dict[str, object]:
    try:
        data = boundary.table(boundary.json_value(text))
    except json.JSONDecodeError as error:
        raise InputError(UNREADABLE) from error
    if data is None:
        raise InputError(UNREADABLE)
    return data


def from_claude(data: dict[str, object]) -> Given:
    tool, cwd = data.get("tool_name"), data.get("cwd")
    tool_input = boundary.table(data.get("tool_input")) or {}
    file_path = tool_input.get("file_path") or tool_input.get("notebook_path")
    command = tool_input.get("command")
    if not isinstance(tool, str) or not isinstance(cwd, str):
        raise InputError(UNREADABLE)
    return Given(
        tool,
        cwd,
        (file_path,) if isinstance(file_path, str) else (),
        command if isinstance(command, str) else None,
        data.get("tool_response"),
    )


def patched_paths(patch: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(found[1]).strip() for found in PATCHED.finditer(patch)))


def from_codex(data: dict[str, object]) -> Given:
    given = from_claude(data)
    if given.tool != PATCH_TOOL:
        return given
    tool_input = boundary.table(data.get("tool_input")) or {}
    patches = [text for text in (tool_input.get(key) for key in PATCH_KEYS) if isinstance(text, str)]
    paths = patched_paths("\n".join(patches))
    if not paths:
        raise InputError(f"{PATCH_TOOL} {NO_TARGET}")
    return Given(EDIT, given.cwd, paths, response=given.response)


def workplace(data: dict[str, object]) -> str:
    cwd = data.get("cwd")
    if isinstance(cwd, str) and cwd:
        return cwd
    spaces = boundary.strings(data.get("workspacePaths"))
    if spaces:
        return spaces[0]
    try:
        return str(gitio.root(Path.cwd()))
    except gitio.GitError:
        return str(Path.cwd())


def from_antigravity(data: dict[str, object]) -> Given:
    call = boundary.table(data.get("toolCall")) or {}
    name, args = call.get("name"), boundary.table(call.get("args")) or {}
    if not isinstance(name, str) or not name:
        raise InputError(UNREADABLE)
    tool, cwd = ANTIGRAVITY_TOOLS.get(name), workplace(data)
    if tool is None:
        return Given(name, cwd)
    target = args.get("CommandLine" if tool == BASH else "Path")
    if not isinstance(target, str) or not target:
        raise InputError(f"{name} {NO_TARGET}")
    return Given(tool, cwd, command=target) if tool == BASH else Given(tool, cwd, (target,))


READERS: dict[str, Callable[[dict[str, object]], Given]] = {
    agents.CLAUDE: from_claude,
    agents.CODEX: from_codex,
    agents.ANTIGRAVITY: from_antigravity,
}


def read(text: str, agent: str) -> Given:
    return READERS[agent](read_table(text))
