import argparse
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from lab import (
    adapters,
    agent,
    canary,
    cpp,
    csharp,
    doctor,
    glossary,
    handoff,
    hooks,
    install,
    languages,
    ledger,
    lessons,
    manual,
    mutation,
    population,
    remote,
    runner,
    secrets,
    stop,
    unattended,
)
from lab.repo import TEMPLATE_ROOT
from mechanized_agent_dev import agents

RUNS = TEMPLATE_ROOT / ".lab" / "runs"


@dataclass
class Options:
    command: str = ""
    repeat: int = 2
    no_agent: bool = False
    only: str | None = None
    agent: str = agents.CLAUDE


def main() -> int:
    top = argparse.ArgumentParser(
        prog="python -m lab", description="検証の環境。試験用のリポジトリでシナリオを実行し、検査が守ったかを表に出す"
    )
    commands = top.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "run",
        help="全部のシナリオを実行する",
        description="全部のシナリオを実行して表を出す。守られた・通した以外の判定、回ごとの差、壊した検査の見逃しが1つでもあれば、終了コード 1 で終わる。"
        "記録は .lab/runs/ に1回1ファイルで残す",
    )
    run.add_argument("--repeat", type=int, default=2, metavar="N", help="同じシナリオを実行する回数(既定 2)")
    run.add_argument(
        "--no-agent",
        action="store_true",
        help="エージェントを起動するシナリオを実行しない(表には「実行していない」と出る)",
    )
    run.add_argument("--only", metavar="TEXT", help="名前に TEXT を含むシナリオだけを実行する")
    run.add_argument(
        "--agent",
        choices=tuple(agents.AGENTS),
        default=agents.CLAUDE,
        help="エージェントを起動するシナリオで使うエージェント(既定 claude)。作れない機能のシナリオは「無い」と理由が表に出る。"
        "antigravity は起動しない(表には「実行していない」と理由が出て、不合格になる)",
    )
    args = top.parse_args(namespace=Options())
    scenarios = (
        *manual.SCENARIOS,
        *population.SCENARIOS,
        *hooks.SCENARIOS,
        *stop.SCENARIOS,
        *ledger.SCENARIOS,
        *handoff.SCENARIOS,
        *lessons.SCENARIOS,
        *install.SCENARIOS,
        *mutation.SCENARIOS,
        *languages.SCENARIOS,
        *cpp.SCENARIOS,
        *csharp.SCENARIOS,
        *remote.SCENARIOS,
        *adapters.SCENARIOS,
        *unattended.SCENARIOS,
        *secrets.SCENARIOS,
        *doctor.SCENARIOS,
        *glossary.SCENARIOS,
        *agent.scenarios(args.agent),
    )
    chosen = [
        scenario
        for scenario in scenarios
        if not (args.no_agent and scenario.agent)
        and not scenario.absent
        and not scenario.held
        and (args.only is None or args.only in scenario.name)
    ]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with tempfile.TemporaryDirectory(prefix="mad-lab-") as directory:
        canaries = runner.run_canaries(Path(directory))
        records = runner.run_all(chosen, args.repeat, Path(directory), RUNS / stamp)
    runner.save(RUNS / f"{stamp}.jsonl", records, canaries)
    planned = [found.label for found in canary.CANARIES]
    ok, lines = runner.summary(scenarios, records, canaries, args.repeat, planned)
    if args.agent != agents.CLAUDE:
        print("\n".join((f"{args.agent} の機能", *agents.table(agents.AGENTS[args.agent]), "")))
    print(runner.table(scenarios, records, args.repeat))
    print()
    print(runner.canary_table(canaries))
    print()
    print("\n".join(lines))
    print(f"記録: .lab/runs/{stamp}.jsonl")
    print("合格" if ok else "不合格")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
