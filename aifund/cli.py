"""aifund stop | resume | status"""

import argparse

from tradingagents.execution.kill_switch import KillSwitch


def main(argv: list[str] | None = None, switch: KillSwitch | None = None) -> None:
    parser = argparse.ArgumentParser(prog="aifund")
    commands = parser.add_subparsers(dest="command", required=True)
    stop = commands.add_parser("stop", help="refuse every new order; does not cancel orders or close positions")
    stop.add_argument("reason", nargs="*")
    commands.add_parser("resume", help="allow orders again")
    commands.add_parser("status", help="show whether trading is stopped")
    args = parser.parse_args(argv)

    switch = switch or KillSwitch()
    if args.command == "stop":
        switch.stop(" ".join(args.reason))
    elif args.command == "resume":
        switch.resume()
    reason = switch.reason()
    print("Trading is allowed." if reason is None else f"Trading is stopped: {reason}")
