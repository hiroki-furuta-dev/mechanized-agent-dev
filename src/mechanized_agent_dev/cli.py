import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path

from mechanized_agent_dev import checks, config, gitio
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
    commands.add_parser("list", help="検査の名前を1行に1つ出す")
    return top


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
    args = parser().parse_args(argv)
    try:
        root = gitio.root(Path.cwd())
        loaded = config.load(root)
        selected = checks.selected(loaded)
        if args.command == "list":
            print("\n".join(selected))
            return 0
        if args.staged:
            changed = gitio.changed_staged(root)
        elif args.base:
            changed = gitio.changed_since(root, args.base)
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
    )
    ok, results, notes = run_checks(context, selected)
    if args.json:
        print(json.dumps({"ok": ok, "checks": [asdict(result) for result in results], "notes": list(notes)}, ensure_ascii=False))
    else:
        print(render(ok, results, notes))
    return 0 if ok else 1
