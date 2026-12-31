import argparse
import datetime
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import FrameType

from mechanized_agent_dev import (
    agent_run,
    agents,
    antigravity,
    boundary,
    checks,
    config,
    cpp,
    csharp,
    doctor,
    gitio,
    glossary,
    hooks,
    init,
    kit,
    lessons,
    parts,
    passed,
    remote,
    remote_mutate,
    review,
    run_report,
    scope,
    stop,
    tools,
)
from mechanized_agent_dev.checks import cpp_build, ledger, python_lint
from mechanized_agent_dev.model import (
    ISOLATIONS,
    Check,
    Config,
    ConfigError,
    Context,
    Part,
    Remote,
    Result,
    ReviewSettings,
    RunSettings,
)

ALLOW_PROTECTED = "MAD_ALLOW_PROTECTED"
ALLOW_WEAKENING = "MAD_ALLOW_WEAKENING"
EMPTY = checks.EMPTY
SLOW_SECONDS = 1.0
SLOW_LABEL = "所要時間(1秒以上かかった検査。長い順)"
UTF8_VARIABLE = "PYTHONUTF8"
ENTRY = "import sys; from mechanized_agent_dev import cli; sys.exit(cli.main())"
PYTHON = "python"
CPP = "cpp"
CSHARP = "csharp"
PART_USE = (
    "--part は --base と、--share か --join のどちらかと一緒に使う。番は 0 から数え、数より小さくする(多くて 20 個)。"
    "直し方: 例: uv run mad check --base main --part 0/3 --share <場所>。全部を1度に流すなら、3つとも付けない"
)
WEEK = 7
UNSTAGED = (
    "--staged は、stage した中身だけを検査する。stage していない変更が作業ツリーに残っているので、検査を始めない。"
    "直し方: 残りも git add するか、git stash --keep-index で退避してから、もう一度実行する(git commit から呼ばれるときは、退避は自動で行われる)"
)


def positive_whole(text: str) -> int:
    if not text.isdecimal() or int(text) == 0:
        raise argparse.ArgumentTypeError(f"正の整数でない: {text}")
    return int(text)


def positive_number(text: str) -> float:
    try:
        found = config.positive(float(text))
    except ValueError:
        found = None
    if found is None:
        raise argparse.ArgumentTypeError(f"0 より大きい数でない: {text}")
    return found


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="mad", description="検査の入口。commit の前の検査と CI も、このコマンドを呼ぶ")
    commands = top.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "check",
        help="全部の検査を実行する",
        description="全部の検査を実行する。1つでも失敗するか、実行した検査が0件なら、終了コード 1 で終わる。"
        "差分は、指定が無ければ作業ツリーと HEAD の差から読む",
        epilog=(
            f"環境変数 {ALLOW_PROTECTED}=1: 保護する対象の変更を通す。人が保護する対象を変えるときだけ使う。"
            f"環境変数 {ALLOW_WEAKENING}=1: テストを弱める変更、テストの実行の設定の変更、台帳の行の書き換えを通す。"
            "人がそれを認めるときだけ使う。"
            f"環境変数 {tools.MEMORY_VARIABLE}=数: テストの実行が使ってよいメモリの上限(MB)。"
            "超えたテストの実行は止めて、失敗にする。既定は機械のメモリの半分"
        ),
    )
    source = check.add_mutually_exclusive_group()
    source.add_argument("--staged", action="store_true", help="差分をインデックスから読む(commit の前の検査)")
    source.add_argument("--base", metavar="REF", help="差分を REF...HEAD から読む(CI)")
    source.add_argument(
        "--since",
        metavar="REF",
        help="差分を、REF から作業ツリーまで読む(終わる前の hook と同じ範囲。hook が時間切れで差し戻したときに使う)",
    )
    check.add_argument(
        "--part",
        metavar="I/N",
        help="検査を N 個に分けたうちの I 番(0 から数える)だけを流す。CI で並べて流すときに使う。--base と、--share か --join が要る",
    )
    place = check.add_mutually_exclusive_group()
    place.add_argument(
        "--share", metavar="DIR", help="1段目: コードを変えて確かめる検査のほかを流し、流したテストの記録を DIR に書く"
    )
    place.add_argument(
        "--join",
        metavar="DIR",
        help="2段目: DIR に集めた記録が全部のテストを1回ずつ含むことを確かめ、コードを変えて確かめる検査を流す",
    )
    check.add_argument("--json", action="store_true", help="結果を JSON で出す")
    check.add_argument(
        "--fast",
        action="store_true",
        help=f"編集のたびに実行する速い検査({', '.join(sorted(checks.fast_names()))})だけを実行する。commit の前と CI では使わない",
    )
    commands.add_parser("list", help="検査の名前を1行に1つ出す")
    commands.add_parser(
        "languages",
        help="言語ごとに、検査の種類と、それを担う検査の名前を出す",
        description="登録されている言語ごとに、このリポジトリで割り当てた場所と、検査の種類("
        + "、".join(kit.KINDS)
        + ")を担う検査の名前を出す。その言語で作れない検査は「無い」と理由が出る",
    )
    hook = commands.add_parser(
        "hook",
        help="エージェントの hook から呼ぶ(入力は標準入力の JSON)",
        description="pre: 編集とコマンドの前に、保護する対象の変更と検査の迂回を拒否する。"
        "post: Python のファイルを変えた編集とコマンドの後に速い検査を実行し、落ちたら終了コード 2 で結果を返す。"
        "stop: 終わる前に全部の検査と検証の係を実行し、落ちたら差し戻す(同じ理由では 3 回まで)。"
        "failure: 失敗したコマンドの文言に合う教訓(lessons/)があれば返す。合わなければ何も出さない",
    )
    hook.add_argument("event", choices=("pre", "post", "stop", "failure"))
    hook.add_argument(
        "--agent",
        choices=tuple(agents.AGENTS),
        default=agents.CLAUDE,
        help="hook を呼ぶエージェント。入力と出力の形をこのエージェントに合わせる(既定 claude)",
    )
    able = commands.add_parser(
        "agents",
        help="エージェントごとに、作れる機能と、無い機能の理由を出す",
        description="対応しているエージェントごとに、機能の種類("
        + "、".join(agents.KINDS)
        + ")を担うものと制約を出す。そのエージェントで作れない機能は「無い」と理由が出る。"
        "--hooks を付けると、表の代わりに、hook の設定の JSON を出す(置き場所: codex は .codex/hooks.json、"
        "antigravity は .agents/hooks.json。claude はプラグインに入っている)",
    )
    able.add_argument(
        "--hooks", choices=tuple(agents.AGENTS), help="このエージェントの、検査の入口を呼ぶ hook の設定を JSON で出す"
    )
    diagnosis = commands.add_parser(
        "doctor",
        help="検査とエージェントの hook が、このリポジトリで働く状態かを点検する",
        description="設定、commit の前の検査、指示ファイルと台帳、エージェントの hook の設定を点検し、"
        f"{config.CONFIG_FILE} を編集する模擬の入力を hook の入口に渡して、拒否が返ることを確かめる。"
        "不合格の項目には直し方が出る。対象は claude と、hook の設定のファイルがあるエージェント。"
        "エージェントそのものは起動しない。終了コードは、不合格が1つでもあれば 1、無ければ 0",
    )
    diagnosis.add_argument(
        "--agent", dest="only", choices=tuple(agents.AGENTS), help="このエージェントだけを、設定が無くても点検する"
    )
    diagnosis.add_argument("--json", action="store_true", help="点検の結果を JSON で出す")
    record = commands.add_parser(
        "ledger",
        help="誤りの台帳に1件足す・類型の一覧を出す",
        description="add: 起きた誤りを台帳に1行足す。同じ類型が 2 件になると、検査が、その類型を止める検査の追加を求める。"
        "list: 記録済みの類型と件数、止めている検査を出す(同じ類型には同じ KIND を使う)",
    )
    record.add_argument("action", choices=("add", "list"))
    record.add_argument(
        "kind", nargs="?", metavar="KIND", help="類型の名前(英小文字と数字をハイフンでつなぐ)。add で使う"
    )
    record.add_argument("what", nargs="?", metavar="WHAT", help="起きた誤りを1文で。add で使う")
    vocabulary = commands.add_parser(
        "glossary",
        help=f"用語集({glossary.FILE})の語の一覧か、比較元からの変更まとめを出す",
        description=f"指定が無ければ、{glossary.FILE} の語を、{glossary.NAME}、{glossary.DEFINITION}、{glossary.AVOID}と"
        "一緒に出す。ファイルが無ければ、書き方の見本を出す。--base か --since を付けると、語の追加、変更、削除のまとめを"
        "出す(PR の説明にそのまま貼れる)。終了コードは、用語集の書式に誤りがあれば 1、比較元を読めなければ 2、ほかは 0",
    )
    origin = vocabulary.add_mutually_exclusive_group()
    origin.add_argument("--base", metavar="REF", help="REF と分かれた所から HEAD までの変更をまとめる")
    origin.add_argument("--since", metavar="REF", help="REF から作業ツリーまでの変更をまとめる")
    vocabulary.add_argument("--json", action="store_true", help="一覧か変更まとめを JSON で出す")
    commands.add_parser(
        "lessons",
        help="標準入力の失敗の文言に合う教訓を出す",
        description="標準入力から失敗の文言を読み、lessons/ の教訓のうち pattern が合うものを出す。合わなければ何も出さない",
    )
    distant = commands.add_parser(
        "remote",
        help="別の機械で検査を実行し、結果のファイルを書く",
        description="run: pyproject.toml の [tool.mad.remote.<NAME>] に書いた検査を、この機械で実行する。"
        "入力の場所(inputs)の中身のハッシュ、合否、件数を結果のファイル(result)に書く。"
        "commit していない変更があるときは実行しない。書いた結果を commit すると、mad check の remote の検査が、"
        "結果が合格で、入力が結果を記録したときから変わっていないことを確かめる。"
        "手元のテストでは確かめられないファイルは、同じ表に mutation = [ファイル…] と書いて、この検査に任せる"
        "(inputs の中のファイルだけ。手元のテストが1か所でも落としたファイルは任せない)。"
        "mutate: mutation に書いたファイルのコードを、ファイルの写しの上で1か所ずつ変えて検査のコマンドを実行し、"
        "落ちたかを同じ結果のファイルに足す。使い方: mad remote mutate NAME [--base REF] -- COMMAND。"
        "--base を付けると、REF との分かれ目から変えた行だけを試す(mad check の --base と同じ REF を渡す)。"
        "同じ表に mutation_verify = true と書くと、手元のテストで生き残った変異は、今の入力で落ちた記録が全部あるときだけ通る。"
        "変異1か所の実行は mutation_timeout 秒(既定 300)で打ち切り、落ちたと数える",
    )
    distant.add_argument("action", choices=("run", "mutate"))
    distant.add_argument("name", metavar="NAME", help="[tool.mad.remote] に書いた検査の名前")
    distant.add_argument(
        "--junit",
        metavar="FILE",
        help="検査のコマンドが書く JUnit の XML。指定すると、合格したテストの数を件数にする。NAME より前に書く。run だけで使う",
    )
    distant.add_argument(
        "--base", metavar="REF", help="REF との分かれ目から変えた行だけで変異を試す。mutate だけで使う"
    )
    distant.add_argument("rest", nargs=argparse.REMAINDER, metavar="-- COMMAND", help="実行する検査のコマンド")
    commands.add_parser(
        "format", help="Python と C++ と C# のファイルの書式を直す(Python は import の並びを含む。意味は変えない)"
    )
    start = commands.add_parser(
        "init",
        help="このリポジトリに、検査を呼ぶための設定を置く",
        description="pyproject.toml に [tool.mad] と pytest の表を足し、commit の前の検査の設定、エージェントの設定、"
        "指示ファイル、.gitignore、空の誤りの台帳を、無ければ置く。既にあるファイルは書き換えない。"
        "commit の前の検査の設定とエージェントの設定が雛形と違うときは、違いを出して終了コード 1 で終わる。"
        "残りの手順(hook を git に入れる、プラグインを入れる)は、終わりに出す",
    )
    start.add_argument(
        "--update",
        action="store_true",
        help="雛形と違う設定を、雛形の中身に置き換える(雛形の新しい版を入れた後に使う)",
    )
    work = commands.add_parser(
        "run",
        help="作業を1つ、新しいプロセスのエージェントに無人で実行させ、外側の検査で合否を決めて報告する",
        description="1つの作業を1つの新しいプロセスで実行する。終わった後に mad check --since <開始の commit> を実行し、"
        "エージェントの報告に頼らずに合否を決める。合格の条件は、変更があり、全部が commit され、検査が全部合格し、"
        "未解決の記録が増えていないこと。作業ツリーに commit していない変更があるときと、同じ作業ツリーで別の mad run が"
        "実行中のときは、始めない。"
        "結果は1件1行で記録し、mad report で集計する。終了コードは、合格が 0、不合格が 1、引数か設定の誤りが 2",
        epilog="上限、実行のコマンド、通知は、pyproject.toml の [tool.mad.run] にも書ける"
        f"(キー: {', '.join(sorted(config.RUN_KEYS))})。引数が優先する。"
        f"環境変数 {agent_run.COMMAND_VARIABLE}=コマンド: エージェントの起動のコマンドを差し替える。"
        "指示は標準入力で渡す。{max_turns} と {max_budget_usd} は上限の値に置き換わる",
    )
    instruction = work.add_mutually_exclusive_group(required=True)
    instruction.add_argument("text", nargs="?", metavar="TEXT", help="作業の指示")
    instruction.add_argument("--file", metavar="FILE", help="作業の指示を読むファイル。- なら標準入力から読む")
    work.add_argument("--name", help="報告と集計に出す作業の名前(既定は、指示の1行目)")
    work.add_argument(
        "--max-turns", type=positive_whole, metavar="N", help=f"ターン数の上限(既定 {RunSettings.max_turns})"
    )
    work.add_argument(
        "--max-budget-usd", type=positive_number, metavar="USD", help=f"費用の上限(既定 {RunSettings.max_budget_usd})"
    )
    work.add_argument(
        "--timeout", type=positive_number, metavar="SECONDS", help=f"実行の時間の上限(既定 {RunSettings.timeout:g} 秒)"
    )
    work.add_argument(
        "--notify",
        metavar="COMMAND",
        help="不合格のときに実行するコマンド。標準入力に、記録と同じ中身と報告の文(text)を JSON で渡す",
    )
    work.add_argument(
        "--review",
        dest="reviewer",
        choices=tuple(agents.AGENTS),
        help="検査に合格した後、このエージェントに差分を1回だけレビューさせる。指摘は実装の側へ1回だけ返す。"
        "直さずに理由を報告しても不合格にはせず、指摘と返答を報告に並べる(既定は [tool.mad.run] の review_agent。無ければ呼ばない)",
    )
    work.add_argument("--notify-always", action="store_true", help="合格のときも通知する")
    work.add_argument(
        "--worktree",
        action=argparse.BooleanOptionalAction,
        help="HEAD から作った一時の作業ツリーと新しいブランチの中で実行する。元の作業ツリーは変えない。"
        "終わったら一時の作業ツリーを消し、commit が増えたブランチだけを残して、名前を報告に出す",
    )
    work.add_argument("--branch", metavar="NAME", help="--worktree で作るブランチの名前(既定は、時刻と短い ID)")
    work.add_argument(
        "--isolate",
        choices=ISOLATIONS,
        help="エージェントのプロセスを閉じ込める方法。systemd は、systemd-run --user の unit の中で動かし、"
        "終わりと時間切れで、別のセッションに切り離されたプロセスも止める。"
        f"使えない環境では始めない(既定 {RunSettings.isolate})",
    )
    work.add_argument("--log", metavar="FILE", help=f"記録のファイル(既定 .git/{run_report.LOG_FILE})")
    work.add_argument("--json", action="store_true", help="報告を JSON で出す")
    second = commands.add_parser(
        "review",
        help="変更の全体を、実装とは別のモデル1社にレビューさせる",
        description="差分をまとめて、1つのエージェントに読み取りだけでレビューさせる。hook からは呼ばない(PR やブランチの単位で使う)。"
        "差分が無ければ呼ばずに終わる。終了コードは、指摘なしが 0、指摘ありが 1、起動の失敗か、読めない答えか、設定の誤りが 2",
        epilog=f"エージェント、コマンド、時間の上限は、pyproject.toml の [tool.mad.review] にも書ける(キー: "
        f"{', '.join(sorted(config.REVIEW_KEYS))})。環境変数 {review.COMMAND_VARIABLE}=コマンド: 起動のコマンドを差し替える。"
        "指示は標準入力で渡し、出力は、選んだエージェントの形として読む",
    )
    compared = second.add_mutually_exclusive_group()
    compared.add_argument("--base", metavar="REF", help="REF と分かれた所から HEAD まで(commit したものだけ)を見せる")
    compared.add_argument(
        "--since", metavar="REF", help="REF から作業ツリーまでを見せる(既定は、終わる前の hook と同じ比較元)"
    )
    second.add_argument(
        "--agent",
        dest="reviewer",
        choices=tuple(agents.AGENTS),
        help=f"レビューするエージェント(既定は [tool.mad.review] の agent。無ければ {ReviewSettings.agent})",
    )
    second.add_argument("--json", action="store_true", help="結果を JSON で出す")
    weekly = commands.add_parser(
        "report",
        help="mad run の記録を集計する(既定は直近 7 日)",
        description="mad run の記録から、件数、合格率、止まった場所と落ちた検査の内訳、費用、トークン、所要時間、"
        "失敗した回の一覧を出す。読めない行は、集計に入れずに件数と行の番号を出す",
    )
    period = weekly.add_mutually_exclusive_group()
    period.add_argument("--days", type=positive_whole, metavar="N", help=f"直近 N 日を集計する(既定 {WEEK})")
    period.add_argument("--since", metavar="YYYY-MM-DD", help="この日の 0 時から今までを集計する")
    weekly.add_argument("--log", metavar="FILE", help=f"記録のファイル(既定 .git/{run_report.LOG_FILE})")
    weekly.add_argument("--json", action="store_true", help="集計を JSON で出す")
    return top


@dataclass(frozen=True)
class Options:
    command: str
    staged: bool
    base: str | None
    since: str | None
    part: str | None
    share: str | None
    join: str | None
    as_json: bool
    fast: bool
    event: str
    agent: str
    only: str | None
    hooks: str | None
    action: str
    kind: str | None
    what: str | None
    update: bool
    name: str | None
    junit: str | None
    rest: tuple[str, ...]
    text: str | None
    file: str | None
    log: str | None
    days: int
    max_turns: int | None
    max_budget_usd: float | None
    timeout: float | None
    notify: str | None
    notify_always: bool
    worktree: bool | None
    branch: str | None
    isolate: str | None
    reviewer: str | None


def based(rest: tuple[str, ...]) -> tuple[str | None, tuple[str, ...]]:
    match rest:
        case ("--base", ref, *after):
            command = after
        case (first, *after) if first.startswith("--base="):
            ref, command = first.removeprefix("--base="), after
        case _:
            return None, rest
    return ref, tuple(command[1:] if command[:1] == ["--"] else command)


def run_remote(root: Path, remotes: tuple[Remote, ...], args: Options) -> int:
    declared = {found.name: found for found in remotes}
    if args.name not in declared:
        print(
            f"[tool.mad.remote] に無い名前: {args.name}。"
            f"直し方: {', '.join(sorted(declared)) or '(まだ1つも無い)'} のどれかを渡すか、pyproject.toml に足す",
            file=sys.stderr,
        )
        return 2
    chosen = declared[args.name]
    if args.action == "mutate":
        base, command = based(args.rest) if args.base is None else (args.base, args.rest)
        code, line = remote_mutate.run(root, chosen, command, base)
    else:
        code, line = remote.run(root, chosen, args.rest, args.junit)
    print(line, file=sys.stdout if code == 0 else sys.stderr)
    return code


def options(argv: Sequence[str] | None) -> Options:
    space = vars(parser().parse_args(argv))
    command: object = space.get("command")
    base: object = space.get("base")
    since: object = space.get("since")
    part: object = space.get("part")
    share: object = space.get("share")
    join: object = space.get("join")
    kind: object = space.get("kind")
    what: object = space.get("what")
    name: object = space.get("name")
    junit: object = space.get("junit")
    hook_settings: object = space.get("hooks")
    only: object = space.get("only")
    listed: object = space.get("rest")
    rest = boundary.strings(listed) or ()
    text: object = space.get("text")
    file: object = space.get("file")
    log: object = space.get("log")
    notify: object = space.get("notify")
    worktree: object = space.get("worktree")
    branch: object = space.get("branch")
    isolate: object = space.get("isolate")
    reviewer: object = space.get("reviewer")
    return Options(
        command=command if isinstance(command, str) else "",
        staged=space.get("staged") is True,
        base=base if isinstance(base, str) else None,
        since=since if isinstance(since, str) else None,
        part=part if isinstance(part, str) else None,
        share=share if isinstance(share, str) else None,
        join=join if isinstance(join, str) else None,
        as_json=space.get("json") is True,
        fast=space.get("fast") is True,
        event=str(space.get("event")),
        agent=str(space.get("agent")),
        only=only if isinstance(only, str) else None,
        hooks=hook_settings if isinstance(hook_settings, str) else None,
        action=str(space.get("action")),
        kind=kind if isinstance(kind, str) else None,
        what=what if isinstance(what, str) else None,
        update=space.get("update") is True,
        name=name if isinstance(name, str) else None,
        junit=junit if isinstance(junit, str) else None,
        rest=rest[1:] if rest[:1] == ("--",) else rest,
        text=text if isinstance(text, str) else None,
        file=file if isinstance(file, str) else None,
        log=log if isinstance(log, str) else None,
        days=run_report.whole(space.get("days")) or WEEK,
        max_turns=run_report.whole(space.get("max_turns")),
        max_budget_usd=run_report.amount(space.get("max_budget_usd")),
        timeout=run_report.amount(space.get("timeout")),
        notify=notify if isinstance(notify, str) else None,
        notify_always=space.get("notify_always") is True,
        worktree=worktree if isinstance(worktree, bool) else None,
        branch=branch if isinstance(branch, str) else None,
        isolate=isolate if isinstance(isolate, str) else None,
        reviewer=reviewer if isinstance(reviewer, str) else None,
    )


def format_python(root: Path, files: tuple[str, ...]) -> tuple[bool, tuple[str, ...]]:
    settings = python_lint.config_args()
    sort_code, sort_lines = tools.module(root, "ruff", "check", *settings, "--select", "I", "--fix", "--", *files)
    code, lines = tools.module(root, "ruff", "format", *settings, "--", *files)
    return max(code, sort_code) == 0, (*sort_lines, *lines)


def format_cpp(root: Path, files: tuple[str, ...]) -> tuple[bool, tuple[str, ...]]:
    absent = cpp.missing("clang-format")
    if absent is not None:
        return False, (absent,)
    code, lines = cpp.run([str(cpp.tool("clang-format")), "-i", *cpp_build.style_args(), "--", *files], root)
    return code == 0, (*lines, f"C++ のファイル {len(files)} 件の書式を直した") if code == 0 else lines


def format_csharp(root: Path, targets: tuple[str, ...]) -> tuple[bool, tuple[str, ...]]:
    absent = csharp.missing()
    if absent is not None:
        return False, (absent,)
    results = [csharp.whitespace(root, target, False) for target in targets]
    lines = tuple(line for _code, found in results for line in found)
    ok = all(code == 0 for code, _found in results)
    return ok, (*lines, f"C# のプロジェクト {len(targets)} 件の書式を直した") if ok else lines


def format_files(root: Path) -> int:
    loaded = config.load(root)
    python = scope.owned(loaded, PYTHON, tools.files(root, "*.py"))
    native = scope.owned(loaded, CPP, tools.files(root, *cpp.PATTERNS))
    sharp = csharp.chosen(
        scope.owned(loaded, CSHARP, tools.files(root, *csharp.SOLUTIONS)),
        scope.owned(loaded, CSHARP, tools.files(root, *csharp.PROJECTS)),
    )
    if not python and not native and not sharp:
        print("書式を直すファイルが無い")
        return 0
    results = [format_python(root, python)] if python else []
    results.extend([format_cpp(root, native)] if native else [])
    results.extend([format_csharp(root, sharp)] if sharp else [])
    print("\n".join(line for _ok, lines in results for line in lines))
    return 0 if all(ok for ok, _lines in results) else 1


def language_table(loaded: Config) -> list[str]:
    lines: list[str] = []
    for language, found in checks.KITS.items():
        places = [entry or "全体" for entry, name in scope.assignments(loaded) if name == language]
        lines.append(f"{language} 場所: {'、'.join(places) if places else '割り当てなし'}")
        lines.extend(kit.table(found))
    if loaded.unchecked:
        lines.append(f"検査の外に置いた場所: {'、'.join(loaded.unchecked)}")
    return lines


def agent_table() -> list[str]:
    return [line for found in agents.AGENTS.values() for line in (found.name, *agents.table(found))]


def agent_hooks(name: str) -> str:
    return json.dumps(agents.hook_settings(agents.AGENTS[name]), ensure_ascii=False, indent=2)


def run_hook(event: str, agent: str, text: str) -> int:
    if agent == agents.ANTIGRAVITY:
        return antigravity.run(event, text)
    if event == "stop":
        return stop.stop(text)
    if event == "failure":
        return hooks.failure(text)
    return hooks.pre(text, agent) if event == "pre" else hooks.post(text, agent)


def diagnose(root: Path, only: str | None, as_json: bool) -> int:
    items = doctor.examine(root, only)
    ok = doctor.passed(items)
    if as_json:
        print(json.dumps({"ok": ok, "items": [asdict(item) for item in items]}, ensure_ascii=False))
    else:
        print(doctor.render(items))
    return 0 if ok else 1


def ledger_entries(root: Path) -> list[ledger.Entry]:
    path = root / ledger.LEDGER_FILE
    lines = ledger.read(path.read_text(encoding="utf-8")) if path.is_file() else []
    return [entry for entry in map(ledger.parse, lines) if isinstance(entry, ledger.Entry)]


def ledger_list(root: Path) -> int:
    entries = ledger_entries(root)
    kinds = dict.fromkeys(entry.kind for entry in entries)
    for kind in kinds:
        same = [entry for entry in entries if entry.kind == kind]
        names = sorted({entry.check for entry in same if entry.check is not None})
        print(f"{kind} {len(same)}件 検査: {', '.join(names) if names else 'なし'} 例: {same[-1].what}")
    if not kinds:
        print("記録は0件")
    return 0


def ledger_add(root: Path, kind: str | None, what: str | None) -> int:
    if kind is None or what is None or not ledger.KIND.fullmatch(kind) or not what.strip():
        print(
            "KIND と WHAT が要る。直し方: uv run mad ledger add <類型の名前> <起きた誤りを1文で> の形で呼ぶ。"
            "類型の名前は英小文字と数字をハイフンでつなぐ。記録済みの類型は uv run mad ledger list で見る",
            file=sys.stderr,
        )
        return 2
    path = root / ledger.LEDGER_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    before = path.read_text(encoding="utf-8") if path.is_file() else ""
    entry = {"date": datetime.date.today().isoformat(), "kind": kind, "what": what.strip(), "check": None}
    separator = "" if not before or before.endswith("\n") else "\n"
    path.write_text(f"{before}{separator}{json.dumps(entry, ensure_ascii=False)}\n", encoding="utf-8")
    entries = ledger_entries(root)
    same = [found for found in entries if found.kind == kind]
    others = dict.fromkeys(found.kind for found in entries if found.kind != kind)
    print(f"記録した: {kind}(この類型は {len(same)} 件)")
    if others:
        counts = "、".join(f"{name}({sum(1 for found in entries if found.kind == name)}件)" for name in others)
        print(f"記録済みのほかの類型: {counts}")
    if others and len(same) == 1:
        print(
            f"{kind} は新しい類型として記録した。上の類型のどれかと同じ誤りなら、同じ名前を使う。"
            f"直し方: {ledger.LEDGER_FILE} の最後の行の kind を、その名前に書き換える(commit の前の行は直せる)"
        )
    if len(same) >= ledger.PROMOTE_AT and all(found.check is None for found in same):
        print(f"同じ類型が {len(same)} 件になった。{ledger.HOW_TO_PROMOTE}")
    return 0


def glossary_sides(root: Path, args: Options) -> tuple[str | None, str | None]:
    if args.base is not None:
        return glossary.text_at(root, gitio.merge_base(root, args.base)), glossary.text_at(root, "HEAD")
    if args.since is not None and not gitio.has_ref(root, f"{args.since}^{{commit}}"):
        raise ConfigError(f"比較元の commit が無い: {args.since}。直し方: 取得済みのブランチか commit を渡す")
    return None if args.since is None else glossary.text_at(root, args.since), glossary.text_at(root, None)


def show_glossary(root: Path, args: Options) -> int:
    before, text = glossary_sides(root, args)
    found = glossary.read(text)
    comparing = args.base is not None or args.since is not None
    if args.as_json:
        body = (
            asdict(glossary.compare(glossary.read(before).terms, found.terms))
            if comparing
            else {"terms": [asdict(term) for term in found.terms]}
        )
        shown = {"file": glossary.FILE, "exists": text is not None, **body, "problems": found.problems}
        print(json.dumps(shown, ensure_ascii=False))
    elif comparing:
        print("\n".join(glossary.summary(before, text)))
    else:
        print("\n".join(glossary.ABSENT if text is None else glossary.listing(found.terms)))
    if found.problems and not args.as_json:
        print("\n".join((*found.problems, *glossary.GUIDE)), file=sys.stderr)
    return 1 if found.problems else 0


def timed(context: Context, run: Check) -> tuple[Result, float]:
    started = time.monotonic()
    result = run(context)
    return result, time.monotonic() - started


def slowest(spent: Sequence[tuple[str, float]]) -> tuple[str, ...]:
    slow = sorted((pair for pair in spent if pair[1] >= SLOW_SECONDS), key=lambda pair: -pair[1])
    if not slow:
        return ()
    return (f"{SLOW_LABEL}: " + "、".join(f"{name} {round(seconds)}秒" for name, seconds in slow),)


def run_checks(
    context: Context, selected: Mapping[str, Check], spent: list[tuple[str, float]] | None = None
) -> tuple[bool, tuple[Result, ...], tuple[str, ...]]:
    measured = tuple(timed(context, run) for run in selected.values())
    results = tuple(result for result, _seconds in measured)
    if spent is not None:
        spent.extend((result.name, seconds) for result, seconds in measured)
    if context.part is None and sum(result.count for result in results) == 0:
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


def needs_utf8(system: str, utf8_mode: int) -> bool:
    return system == "nt" and utf8_mode == 0


def in_utf8(arguments: Sequence[str]) -> int:
    command = [sys.executable, "-P", "-X", "utf8", "-c", ENTRY, *arguments]
    return subprocess.run(command, env={**os.environ, UTF8_VARIABLE: "1"}, check=False).returncode


def part_of(args: Options) -> Part | None:
    place = args.share or args.join
    if args.part is None and place is None:
        return None
    found = (
        None
        if args.part is None or place is None
        else parts.parse(args.part, Path(place).resolve(), args.join is not None)
    )
    if found is None or not args.base or args.fast:
        raise ConfigError(PART_USE)
    return found


def instruction(args: Options) -> str:
    if args.file is None:
        return args.text or ""
    if args.file == "-":
        return sys.stdin.read()
    try:
        return Path(args.file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"作業の指示を読めない: {error}。直し方: --file に、UTF-8 のファイルのパスを渡す") from error


def run_settings(args: Options, declared: RunSettings) -> RunSettings:
    notify = declared.notify if args.notify is None else config.command_words(args.notify)
    if notify is None:
        raise ConfigError(
            f"--notify のコマンドを読めない: {args.notify}。直し方: 空でないコマンドを渡し、引用符を閉じる"
        )
    separate = declared.worktree if args.worktree is None else args.worktree
    if args.branch is not None and not separate:
        raise ConfigError("--branch は、一時の作業ツリーで実行するときだけ使える。直し方: --worktree も付ける")
    return replace(
        declared,
        max_turns=args.max_turns or declared.max_turns,
        max_budget_usd=args.max_budget_usd or declared.max_budget_usd,
        timeout=args.timeout or declared.timeout,
        notify=notify,
        notify_always=args.notify_always or declared.notify_always,
        worktree=separate,
        isolate=args.isolate or declared.isolate,
        review_agent=args.reviewer or declared.review_agent,
    )


def leave(number: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + number)


@contextmanager
def cleaning_up_when_stopped() -> Generator[None]:
    before = signal.signal(signal.SIGTERM, leave)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, before)


def run_job(root: Path, loaded: Config, args: Options) -> int:
    settings = run_settings(args, loaded.run)
    job = agent_run.job(instruction(args), args.name)
    log = run_report.default_log(root) if args.log is None else Path(args.log).resolve()
    try:
        log.open("a", encoding="utf-8").close()
    except OSError as error:
        raise ConfigError(f"記録のファイルに書けない: {error}。直し方: --log に、書ける場所のパスを渡す") from error
    checker = [sys.executable, "-P", "-X", "utf8", "-c", ENTRY]
    with cleaning_up_when_stopped():
        record = agent_run.run(root, job, settings, checker, args.branch, loaded.review)
    place = f"記録: {log}"
    try:
        run_report.append(log, record)
    except OSError as error:
        place = f"記録に失敗した: {error}"
        print(place, file=sys.stderr)
    sent = agent_run.notify(root, record, settings)
    if sent is not None and not sent[0]:
        print(f"通知: {sent[1]}", file=sys.stderr)
    if args.as_json:
        print(json.dumps({**asdict(record), "notified": None if sent is None else sent[1]}, ensure_ascii=False))
    else:
        print("\n".join((run_report.render(record), *(() if sent is None else (f"通知: {sent[1]}",)), place)))
    return 0 if record.ok else 1


def review_change(root: Path, settings: ReviewSettings, args: Options) -> int:
    target = (
        review.worktree(root, args.since or stop.base_ref(root))
        if args.base is None
        else review.branch(root, args.base)
    )
    found = review.examine(root, target, settings, args.reviewer)
    code = found.code()
    if args.as_json:
        body = {"ok": code == 0, "agent": found.agent, "kind": found.kind, "findings": found.findings()}
        print(json.dumps({**body, "reason": found.text if code == 2 else ""}, ensure_ascii=False))
    else:
        print(review.render(found), file=sys.stderr if code == 2 else sys.stdout)
    return code


def report_runs(root: Path, args: Options) -> int:
    now = datetime.datetime.now().astimezone()
    try:
        since = (
            now - datetime.timedelta(days=args.days)
            if args.since is None
            else datetime.datetime.strptime(args.since, "%Y-%m-%d").astimezone()
        )
    except (ValueError, OverflowError) as error:
        raise ConfigError(
            f"集計の期間を読めない: {error}。直し方: --since 2026-01-31 か --days 7 の形で渡す"
        ) from error
    if args.log is not None and not Path(args.log).is_file():
        raise ConfigError(f"記録のファイルが無い: {args.log}。直し方: mad run の --log に渡したパスを渡す")
    log = run_report.default_log(root) if args.log is None else Path(args.log)
    summary = run_report.aggregate(run_report.read(log), since, now)
    print(json.dumps(asdict(summary), ensure_ascii=False) if args.as_json else run_report.render_summary(summary))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    if needs_utf8(os.name, sys.flags.utf8_mode):
        return in_utf8(sys.argv[1:] if argv is None else argv)
    args = options(argv)
    if args.command == "hook":
        return run_hook(args.event, args.agent, sys.stdin.read())
    if args.command == "agents":
        print("\n".join(agent_table()) if args.hooks is None else agent_hooks(args.hooks))
        return 0
    try:
        root = gitio.root(Path.cwd())
        if args.command == "format":
            return format_files(root)
        if args.command == "init":
            report = init.run(root, args.update)
            print("\n".join(report.lines))
            return report.code
        if args.command == "lessons":
            print(lessons.advice(root, sys.stdin.read(), "manual"), end="")
            return 0
        if args.command == "ledger":
            return ledger_list(root) if args.action == "list" else ledger_add(root, args.kind, args.what)
        if args.command == "glossary":
            return show_glossary(root, args)
        if args.command == "doctor":
            return diagnose(root, args.only, args.as_json)
        if args.command == "report":
            return report_runs(root, args)
        loaded = config.load(root)
        if args.command == "run":
            return run_job(root, loaded, args)
        if args.command == "review":
            return review_change(root, loaded.review, args)
        if args.command == "remote":
            return run_remote(root, loaded.remote, args)
        if args.command == "languages":
            print("\n".join(language_table(loaded)))
            return 0
        selected = checks.selected(loaded, args.fast, root)
        if args.command == "list":
            print("\n".join(selected))
            return 0
        part = part_of(args)
        before_ref, after = "HEAD", "worktree"
        if args.staged:
            if gitio.has_unstaged(root):
                print(UNSTAGED, file=sys.stderr)
                return 2
            changed, after = gitio.changed_staged(root), "index"
        elif args.base:
            changed = gitio.changed_since(root, args.base)
            before_ref, after = gitio.merge_base(root, args.base), "head"
        elif args.since:
            changed, before_ref = gitio.changed_against(root, args.since), args.since
        else:
            changed = gitio.changed_worktree(root)
        whole = after == "worktree" and not args.fast and (args.since is not None or gitio.has_ref(root, "HEAD"))
        examined = passed.key(root, before_ref) if whole else ""
    except (ConfigError, gitio.GitError) as error:
        print(error, file=sys.stderr)
        return 2
    context = Context(
        root=root,
        config=loaded,
        changed=changed,
        allow_protected=os.environ.get(ALLOW_PROTECTED) == "1",
        allow_weakening=os.environ.get(ALLOW_WEAKENING) == "1",
        check_names=frozenset(selected),
        before_ref=before_ref,
        after=after,
        part=part,
    )
    flowing = selected if part is None else checks.parted(selected, part)
    spent = list[tuple[str, float]]()
    try:
        ok, results, notes = run_checks(context, flowing, spent)
        notes = (*notes, *tools.gaps())
    except gitio.GitError as error:
        print(error, file=sys.stderr)
        return 2
    if ok and args.staged:
        gitio.remember_checked_tree(root)
    allowed = context.allow_protected or context.allow_weakening
    if ok and whole and not allowed and passed.key(root, before_ref) == examined:
        passed.remember(root, examined)
    if args.as_json:
        print(
            json.dumps(
                {"ok": ok, "checks": [asdict(result) for result in results], "notes": list(notes)}, ensure_ascii=False
            )
        )
    else:
        print(render(ok, results, notes))
    for line in slowest(spent):
        print(line, file=sys.stderr)
    return 0 if ok else 1
