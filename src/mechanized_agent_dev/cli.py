import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from mechanized_agent_dev import checks, config, gitio, hooks, stop, tools
from mechanized_agent_dev.checks import python_lint
from mechanized_agent_dev.model import Check, ConfigError, Context, Result

ALLOW_PROTECTED = "MAD_ALLOW_PROTECTED"
EMPTY = (
    "実行した検査が0件だった。直し方: 検査の対象(テスト、変更したファイル)がある状態で実行する。"
    "テストが無いなら tests/ に足す"
)


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="mad", description="検査の入口。commit の前の検査と CI も、このコマンドを呼ぶ")
    commands = top.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "check",
        help="全部の検査を実行する",
        description="全部の検査を実行する。1つでも失敗するか、実行した検査が0件なら、終了コード 1 で終わる。"
        "差分は、指定が無ければ作業ツリーと HEAD の差から読む",
        epilog=f"環境変数 {ALLOW_PROTECTED}=1: 保護する対象の変更を通す。人が保護する対象を変えるときだけ使う",
    )
    source = check.add_mutually_exclusive_group()
    source.add_argument("--staged", action="store_true", help="差分をインデックスから読む(commit の前の検査)")
    source.add_argument("--base", metavar="REF", help="差分を REF...HEAD から読む(CI)")
    check.add_argument("--json", action="store_true", help="結果を JSON で出す")
    check.add_argument(
        "--fast",
        action="store_true",
        help=f"編集のたびに実行する速い検査({', '.join(sorted(checks.FAST))})だけを実行する。commit の前と CI では使わない",
    )
    commands.add_parser("list", help="検査の名前を1行に1つ出す")
    hook = commands.add_parser(
        "hook",
        help="エージェントの hook から呼ぶ(入力は標準入力の JSON)",
        description="pre: 編集とコマンドの前に、保護する対象の変更と検査の迂回を拒否する。"
        "post: Python のファイルを変えた編集とコマンドの後に速い検査を実行し、落ちたら終了コード 2 で結果を返す。"
        "stop: 終わる前に全部の検査と検証の係を実行し、落ちたら差し戻す(同じ理由では 3 回まで)",
    )
    hook.add_argument("event", choices=("pre", "post", "stop"))
    commands.add_parser("format", help="Python のファイルの書式を直す(import の並びを含む。意味は変えない)")
    return top


@dataclass(frozen=True)
class Options:
    command: str
    staged: bool
    base: str | None
    as_json: bool
    fast: bool
    event: str


def options(argv: Sequence[str] | None) -> Options:
    space = vars(parser().parse_args(argv))
    command: object = space.get("command")
    base: object = space.get("base")
    return Options(
        command=command if isinstance(command, str) else "",
        staged=space.get("staged") is True,
        base=base if isinstance(base, str) else None,
        as_json=space.get("json") is True,
        fast=space.get("fast") is True,
        event=str(space.get("event")),
    )


def format_files(root: Path) -> int:
    files = tools.python_files(root)
    if not files:
        print("Python のファイルが無い")
        return 0
    config = python_lint.config_args()
    sort_code, sort_lines = tools.module(root, "ruff", "check", *config, "--select", "I", "--fix", "--", *files)
    code, lines = tools.module(root, "ruff", "format", *config, "--", *files)
    print("\n".join((*sort_lines, *lines)))
    return 0 if code == 0 and sort_code == 0 else 1


def run_checks(context: Context, selected: Mapping[str, Check]) -> tuple[bool, tuple[Result, ...], tuple[str, ...]]:
    results = tuple(run(context) for run in selected.values())
    if sum(result.count for result in results) == 0:
        return False, results, (EMPTY,)
    return all(result.ok for result in results), results, ()


def render(ok: bool, results: Sequence[Result], notes: Sequence[str]) -> str:
    lines: list[str] = []
    for result in results:
        lines.append(f"{'ok' if result.ok else 'NG'} {result.name} {result.count}件")
        lines.extend(f"    {message}" for message in result.messages)
    lines.extend(notes)
    lines.append("合格" if ok else "不合格")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    args = options(argv)
    if args.command == "hook":
        text = sys.stdin.read()
        if args.event == "stop":
            return stop.stop(text)
        return hooks.pre(text) if args.event == "pre" else hooks.post(text)
    try:
        root = gitio.root(Path.cwd())
        if args.command == "format":
            return format_files(root)
        loaded = config.load(root)
        selected = checks.selected(loaded, args.fast)
        if args.command == "list":
            print("\n".join(selected))
            return 0
        before_ref, after = "HEAD", "worktree"
        if args.staged:
            changed, after = gitio.changed_staged(root), "index"
        elif args.base:
            changed = gitio.changed_since(root, args.base)
            before_ref, after = gitio.merge_base(root, args.base), "head"
        else:
            changed = gitio.changed_worktree(root)
    except (ConfigError, gitio.GitError) as error:
        print(error, file=sys.stderr)
        return 2
    context = Context(
        root=root,
        config=loaded,
        changed=changed,
        allow_protected=os.environ.get(ALLOW_PROTECTED) == "1",
        check_names=frozenset(selected),
        before_ref=before_ref,
        after=after,
    )
    ok, results, notes = run_checks(context, selected)
    if args.as_json:
        print(
            json.dumps(
                {"ok": ok, "checks": [asdict(result) for result in results], "notes": list(notes)}, ensure_ascii=False
            )
        )
    else:
        print(render(ok, results, notes))
    return 0 if ok else 1
