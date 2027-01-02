"""Prices for the research agents, from the point-in-time Tiingo store.

Everything is read as it was known on the trade date, so an agent researching a
past date cannot see later bars, splits or dividends.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from llm_trading import get_actions, get_data

from .config import get_config
from .y_finance import get_stock_stats_indicators_window, get_YFin_data_online

logger = logging.getLogger(__name__)

# Yahoo's prices always include later splits and dividends. That is harmless only
# when the trade date is so recent that there are none: up to a long weekend ago.
LIVE_DAYS = 4
# Today's bar arrives in the evening, and one more weekday may be a holiday.
MAX_MISSING_WEEKDAYS = 2

_ACTION_TEXT = {
    "split": "split, {:g} new shares per old share",
    "dividend": "dividend, ${:.4g} per share",
    "spinoff": "spin-off, worth about ${:.4g} per share",
}


class PriceDataError(LookupError):
    """No trustworthy prices. Research must stop rather than carry on without them."""


def get_stock(symbol: str, start_date: str, end_date: str, as_of: Optional[str] = None) -> str:
    """Daily bars from start_date to end_date as CSV, adjusted as known on `as_of`."""
    start, end = _parse(start_date), _parse(end_date)
    as_of = as_of or end_date
    bars = _load(symbol, as_of)
    if bars is None:
        return _yahoo_note(symbol) + get_YFin_data_online(symbol, start_date, end_date)

    newest = bars["Date"].iloc[-1].date()
    bars = bars[(bars["Date"] >= pd.Timestamp(start)) & (bars["Date"] <= pd.Timestamp(end))]
    if bars.empty:
        return f"No data found for symbol '{symbol}' between {start_date} and {end_date}"
    lines = [
        f"# Stock data for {symbol.upper()} from {start_date} to {end_date}",
        f"# Total records: {len(bars)}",
        f"# Source: Tiingo, as known on {as_of}. Newest bar available: {newest}",
        "# Prices are adjusted for the splits, dividends and spin-offs known by then.",
    ]
    for action in _read(get_actions, symbol, as_of).to_pylist():
        if start <= action["ex_date"] <= end and action["value"] is not None:
            text = _ACTION_TEXT[action["action_type"]].format(action["value"])
            lines.append(f"# {action['ex_date']}: {text}")
    return "\n".join(lines) + "\n\n" + bars.round(2).to_csv(index=False)


def get_indicator(
    symbol: str, indicator: str, curr_date: str, look_back_days: int, as_of: Optional[str] = None
) -> str:
    """One technical indicator, computed from the same bars that get_stock returns."""
    _parse(curr_date)
    bars = _load(symbol, as_of or curr_date)
    if bars is None:
        return _yahoo_note(symbol) + get_stock_stats_indicators_window(
            symbol, indicator, curr_date, look_back_days
        )
    return get_stock_stats_indicators_window(
        symbol, indicator, curr_date, look_back_days, load=lambda *_: bars.copy()
    )


def _load(symbol: str, as_of: str) -> Optional[pd.DataFrame]:
    """Bars known on `as_of`, or None if Yahoo should be used instead."""
    day = _parse(as_of)
    try:
        table = _read(get_data, symbol, as_of)
    except (LookupError, ValueError):  # never fetched, or not a symbol the store can hold
        if (_today() - day).days <= LIVE_DAYS:
            logger.warning("%s is not in the local price store; using Yahoo Finance", symbol)
            return None
        raise PriceDataError(
            f"{symbol} is not in the local price store. Yahoo is not used for a past date "
            f"({as_of}) because its prices include later splits and dividends. Add the ticker to "
            "llm_trading/config.toml and run `uv run llm-trading fetch`."
        ) from None
    if not table.num_rows:
        raise PriceDataError(f"The local price store has no {symbol} bars as early as {as_of}.")

    newest = table["date"][-1].as_py()
    if np.busday_count(newest, day) > MAX_MISSING_WEEKDAYS:
        raise PriceDataError(
            f"The newest stored {symbol} bar for {as_of} is from {newest}. "
            "Run `uv run llm-trading fetch`."
        )
    columns = {"date": "Date"} | {
        f"adj_{name}": name.title() for name in ("open", "high", "low", "close", "volume")
    }
    bars = table.select(list(columns)).to_pandas().rename(columns=columns)
    bars["Date"] = pd.to_datetime(bars["Date"])
    bars["Volume"] = bars["Volume"].round().astype("int64")
    return bars


def _read(reader, symbol: str, as_of: str):
    # "assumed" treats backfilled bars as known on their own day. "strict" would
    # show nothing before the day the store was first filled.
    data_dir = get_config().get("price_data_dir")
    return reader(symbol.upper(), _parse(as_of), mode="assumed", data_dir=data_dir)


def _parse(day: str) -> date:
    return datetime.strptime(day, "%Y-%m-%d").date()


def _today() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def _yahoo_note(symbol: str) -> str:
    return f"# Source: Yahoo Finance, because {symbol.upper()} is not in the local Tiingo store\n"
