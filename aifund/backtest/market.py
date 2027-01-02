"""What really happened each day. Only the simulated broker may see this.

It is read as known at the end of the backtest, so it can show the future. It must
never be passed to a strategy.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from aifund.brokers import Action
from llm_trading import get_actions
from llm_trading.bulk import BulkReader


@dataclass
class Day:
    opens: dict[str, float] = field(default_factory=dict)
    closes: dict[str, float] = field(default_factory=dict)
    actions: list[Action] = field(default_factory=list)


def load_days(
    reader: BulkReader,
    symbols: Iterable[str],
    start: date,
    end: date,
    data_dir: Path | None,
    as_of: datetime | None = None,
) -> dict[date, Day]:
    """Every day from `start` to `end` on which any of the symbols traded, in order.

    As known at `as_of`, by default the end of `end`.
    """
    symbols = list(symbols)
    days: dict[date, Day] = defaultdict(Day)
    as_of = as_of or end
    bars = reader.read(symbols, as_of)
    for (symbol, stamp), opened, closed in zip(bars.index, bars["open"], bars["close"]):
        if start <= stamp.date() <= end:
            day = days[stamp.date()]
            day.closes[symbol] = closed
            if opened > 0:
                day.opens[symbol] = opened
    for symbol in symbols:
        for row in get_actions(symbol, as_of, reader.mode, data_dir).to_pylist():
            # A spin-off on the first known bar has no value, and nobody held it before.
            if start <= row["ex_date"] <= end and row["value"] is not None:
                days[row["ex_date"]].actions.append(Action(symbol, row["action_type"], row["value"]))
    return dict(sorted(days.items()))
