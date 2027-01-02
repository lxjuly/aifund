import argparse
import os
import sys
import tomllib
import uuid
from pathlib import Path

import httpx

from .checks import check_data
from .fetch import fetch_ticker, make_client, start_date
from .landing import DEFAULT_DATA_DIR
from .read import get_data

DEFAULT_CONFIG = Path(__file__).with_name("config.toml")


def fetch(args) -> int:
    token = os.environ.get("TIINGO_API_TOKEN")
    if not token:
        print("Set TIINGO_API_TOKEN first.", file=sys.stderr)
        return 2
    config = tomllib.loads(args.config.read_text())
    run_id = uuid.uuid4().hex[:12]
    failed = False
    with make_client(token) as client:
        for ticker in config["tickers"]:
            try:
                start = start_date(args.data_dir, ticker, config["backfill_start"], args.full)
                print(f"{ticker}: {fetch_ticker(client, args.data_dir, ticker, start, run_id)}")
            except (httpx.HTTPError, ValueError) as error:
                failed = True
                print(f"{ticker}: failed: {error}", file=sys.stderr)
    return int(failed)


def show(args) -> int:
    try:
        table = get_data(args.ticker, args.as_of, args.mode, args.data_dir)
    except (LookupError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"{table.num_rows} rows")
    for row in table.slice(max(0, table.num_rows - args.tail)).to_pylist():
        flag = " (assumed)" if row["known_at_assumed"] else ""
        print(f"{row['date']}  close {row['close']:.2f}  adj {row['adj_close']:.4f}  "
              f"known {row['known_at']:%Y-%m-%d %H:%M}Z{flag}")
    return 0


def check(args) -> int:
    config = tomllib.loads(args.config.read_text())
    problems = check_data(config["tickers"], args.data_dir)
    for ticker, found in problems.items():
        print(f"{ticker}: {f'{len(found)} problems' if found else 'ok'}")
        for problem in found:
            print(f"  {problem}")
    return int(any(problems.values()))


def main() -> int:
    parser = argparse.ArgumentParser(prog="llm-trading")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    commands = parser.add_subparsers(required=True)

    p = commands.add_parser("fetch", help="land new bars for every configured ticker")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--full", action="store_true", help="refetch from backfill_start")
    p.set_defaults(run=fetch)

    p = commands.add_parser("check", help="check the landed data, offline")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.set_defaults(run=check)

    p = commands.add_parser("show", help="print bars as known at a date")
    p.add_argument("ticker")
    p.add_argument("as_of")
    p.add_argument("--mode", choices=["strict", "assumed"], default="strict")
    p.add_argument("--tail", type=int, default=10)
    p.set_defaults(run=show)

    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
