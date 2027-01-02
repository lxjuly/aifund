"""No strategy can see the future.

Two markets are identical up to a cutoff and completely different after it. Whatever
a strategy is told up to the cutoff, and whatever it decides, must be the same in both.
"""

import random
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from aifund.features import FEATURES
from aifund.strategies import Context, Targets, decide, momentum
from llm_trading.bulk import BulkReader

sys.path.insert(0, str(Path(__file__).parent))
from market import SYMBOLS, land_all, random_walks, weekdays  # noqa: E402

DAYS = weekdays(date(2022, 1, 3), 560)
CUTOFF = 470


def corrupt(market):
    """Replace every bar after the cutoff: new prices, splits, dividends and volumes."""
    rng = random.Random(99)
    wrecked = {}
    for symbol, bars in market.items():
        after = [
            {**b, **{c: rng.uniform(1, 900) for c in ("open", "high", "low", "close", "volume")},
             "splitFactor": rng.choice([1, 0.1, 7]), "divCash": rng.choice([0, 0.9])}
            for b in bars[CUTOFF + 1:]
        ]
        wrecked[symbol] = bars[: CUTOFF + 1] + after
    return wrecked


@pytest.fixture(scope="module")
def readers(tmp_path_factory):
    real, wrecked = tmp_path_factory.mktemp("real"), tmp_path_factory.mktemp("wrecked")
    market = random_walks(DAYS)
    land_all(real, market)
    land_all(wrecked, corrupt(market))
    # The wrecked store also gets late corrections to bars from before the cutoff.
    late = {s: [{**b, "close": b["close"] * 3} for b in bars[:CUTOFF]] for s, bars in market.items()}
    land_all(wrecked, late, datetime(2030, 2, 1, tzinfo=UTC), "late")
    return [BulkReader(SYMBOLS, "assumed", d) for d in (real, wrecked)]


class Snoop:
    """Records everything the context will tell it."""

    name = "snoop"

    def __init__(self):
        self.seen = []

    def decide(self, ctx):
        self.seen.append((ctx.as_of, ctx.universe, dict(ctx.weights)))
        for lookback in (None, 1, 20, 10_000):
            self.seen.append(ctx.bars(lookback=lookback).to_csv())
        self.seen.append(ctx.bars(SYMBOLS[:1]).to_csv())
        self.seen.append(ctx.features(FEATURES).to_csv())
        return None


class Cheat:
    """Reads tomorrow's prices by going around the context."""

    name = "cheat"

    def __init__(self, reader):
        self.reader = reader

    def decide(self, ctx):
        future = self.reader.read(ctx.universe, "2029-01-01")["close"].unstack("ticker")
        tomorrow = future[future.index.date > ctx.as_of.date()].iloc[0]
        # Weighting by price means any change to tomorrow's prices shows up.
        return Targets((tomorrow / tomorrow.sum()).to_dict())


def run(strategy, reader, days):
    held, decisions = {}, []
    for day in days:
        targets = decide(strategy, Context(reader, day, SYMBOLS, held))
        held = dict(targets.weights) if targets else held
        decisions.append(targets)
    return decisions


def test_the_context_tells_every_strategy_the_same_in_both_worlds(readers):
    snoops = [Snoop(), Snoop()]
    for snoop, reader in zip(snoops, readers):
        run(snoop, reader, [*DAYS[250:CUTOFF + 1:16], DAYS[CUTOFF]])
    assert len(snoops[0].seen) > 30
    assert snoops[0].seen == snoops[1].seen


def test_the_two_worlds_do_differ_after_the_cutoff(readers):
    # Without this, the test above could pass because the corruption did nothing.
    snoops = [Snoop(), Snoop()]
    for snoop, reader in zip(snoops, readers):
        run(snoop, reader, [DAYS[CUTOFF + 1]])
    assert snoops[0].seen != snoops[1].seen


def test_momentum_decides_the_same_in_both_worlds(readers):
    days = DAYS[250:CUTOFF + 1]
    real, wrecked = (run(momentum(2), reader, days) for reader in readers)
    assert real == wrecked
    assert len({frozenset(t.weights) for t in real if t}) > 2, "the choice never changed, so this proves little"


def test_a_cheat_is_caught(readers):
    days = DAYS[CUTOFF - 5:CUTOFF + 1]
    real, wrecked = (run(Cheat(reader), reader, days) for reader in readers)
    # Only the cutoff day's decision can use a wrecked bar.
    assert real[:-1] == wrecked[:-1] and real[-1] != wrecked[-1]


def test_todays_bar_is_invisible_until_it_is_published(readers):
    day = DAYS[CUTOFF].isoformat()
    newest = [
        Context(readers[0], f"{day}T{time}-04:00", SYMBOLS).bars().index.get_level_values("date").max().date()
        for time in ("16:00:00", "20:29:59", "20:30:00")
    ]
    assert newest == [DAYS[CUTOFF - 1], DAYS[CUTOFF - 1], DAYS[CUTOFF]]
