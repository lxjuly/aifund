"""A small invented market for pipeline tests."""

import math
import random
from datetime import UTC, date, datetime, timedelta

from llm_trading.landing import land

SYMBOLS = ("AAA", "BBB", "CCC", "DDD")


def weekdays(start: date, count: int) -> list[date]:
    days = (start + timedelta(d) for d in range(count * 2))
    return [d for d in days if d.weekday() < 5][:count]


def bar(day: date, close: float, *, div=0.0, split=1.0, volume=1000) -> dict:
    return dict(date=day.isoformat(), open=close, high=close * 1.01, low=close * 0.99, close=close,
                volume=volume, divCash=div, splitFactor=split)


def random_walks(days: list[date], seed: int = 3, symbols=SYMBOLS) -> dict[str, list[dict]]:
    """Prices with a few splits and dividends, which change the adjusted history."""
    rng = random.Random(seed)
    market = {}
    for offset, symbol in enumerate(symbols):
        price, bars = 100.0, []
        for i, day in enumerate(days):
            price *= math.exp(rng.gauss(0.0003, 0.02))
            split = 2.0 if i % 90 == 40 + offset else 1.0
            price /= split
            bars.append(bar(day, price, split=split, div=0.4 if i % 63 == 30 else 0.0))
        market[symbol] = bars
    return market


def land_all(data_dir, market: dict[str, list[dict]], when=datetime(2030, 1, 1, tzinfo=UTC), run="r"):
    for symbol, bars in market.items():
        land(data_dir, symbol, bars, when, run)
