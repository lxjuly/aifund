"""aifund backtest | runs | stop | resume | status"""

import argparse
from datetime import date, timedelta
from pathlib import Path

from aifund.backtest import Settings
from aifund.evaluation import HOLDOUT_START, HoldoutUsed, check_holdout, evaluate, save, saved_runs
from aifund.risk import PAPER, RESEARCH
from aifund.strategies import momentum
from aifund.universe import SECTOR_ETFS
from llm_trading.landing import DEFAULT_DATA_DIR
from tradingagents.execution.kill_switch import KillSwitch

STRATEGIES = {"momentum": momentum}
PROFILES = {p.name: p for p in (RESEARCH, PAPER)}
LAST_OPEN_DAY = HOLDOUT_START - timedelta(days=1)


def main(argv: list[str] | None = None, switch: KillSwitch | None = None) -> None:
    parser = argparse.ArgumentParser(prog="aifund")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    commands = parser.add_subparsers(dest="command", required=True)

    test = commands.add_parser("backtest", help="test a strategy on the sector ETFs, print the report and save it")
    test.add_argument("strategy", choices=STRATEGIES)
    test.add_argument("--hold", type=int, default=3, help="how many symbols to hold")
    test.add_argument("--start", type=date.fromisoformat)
    test.add_argument("--end", type=date.fromisoformat)
    test.add_argument("--schedule", choices=["daily", "weekly", "monthly"], default="monthly")
    test.add_argument("--cash", type=float, default=100_000.0)
    test.add_argument("--slippage", type=float, default=5.0, help="basis points per side")
    test.add_argument("--risk", choices=PROFILES, default="research")
    test.add_argument("--random", type=int, default=100, help="how many random portfolios to compare with")
    test.add_argument("--holdout", action="store_true",
                      help=f"use the data from {HOLDOUT_START} on, which each strategy may do once")

    commands.add_parser("runs", help="list the saved backtests")
    stop = commands.add_parser("stop", help="refuse every new order; does not cancel orders or close positions")
    stop.add_argument("reason", nargs="*")
    commands.add_parser("resume", help="allow orders again")
    commands.add_parser("status", help="show whether trading is stopped")
    args = parser.parse_args(argv)

    if args.command == "backtest":
        try:
            _backtest(args)
        except (HoldoutUsed, LookupError, ValueError) as problem:
            parser.exit(1, f"{problem}\n")
    elif args.command == "runs":
        _list_runs(args.data_dir / "runs")
    else:
        _kill_switch(args, switch or KillSwitch())


def _backtest(args) -> None:
    strategy = STRATEGIES[args.strategy](args.hold)
    runs_dir = args.data_dir / "runs"
    # A holdout run decides on the last day before it, to be invested from its first day.
    start = args.start or (LAST_OPEN_DAY if args.holdout else date(2015, 1, 1))
    end = args.end or (date.today() if args.holdout else LAST_OPEN_DAY)
    check_holdout(strategy, end, args.holdout, runs_dir)
    settings = Settings(start, end, cash=args.cash, schedule=args.schedule, slippage_bps=args.slippage,
                        risk=PROFILES[args.risk])
    evaluation = evaluate(strategy, SECTOR_ETFS, settings, random_runs=args.random, data_dir=args.data_dir)
    saved = save(evaluation, holdout=args.holdout, runs_dir=runs_dir)
    print((saved.folder / "report.md").read_text(encoding="utf-8"))
    print(f"Saved in {saved.folder}")


def _list_runs(runs_dir: Path) -> None:
    runs = saved_runs(runs_dir)
    for run in runs:
        settings = run.record["settings"]
        print(f"{run.id}  {settings['start']} to {settings['end']}{'  holdout' if run.record['holdout'] else ''}")
    if not runs:
        print("No saved backtests.")


def _kill_switch(args, switch: KillSwitch) -> None:
    if args.command == "stop":
        switch.stop(" ".join(args.reason))
    elif args.command == "resume":
        switch.resume()
    reason = switch.reason()
    print("Trading is allowed." if reason is None else f"Trading is stopped: {reason}")
