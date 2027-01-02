import math
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from aifund.portfolio import top_n
from aifund.strategies import Context, Targets, decide, momentum
from llm_trading.bulk import BulkReader

sys.path.insert(0, str(Path(__file__).parent))
from market import bar, land_all, weekdays  # noqa: E402

DAYS = weekdays(date(2022, 1, 3), 260)


def steady(growth, days=DAYS, recent=0.0):
    """Constant daily growth, with a different rate over the latest 21 days."""
    price, bars = 100.0, []
    for i, day in enumerate(days):
        price *= 1 + (recent if i >= len(days) - 21 else growth)
        bars.append(bar(day, price))
    return bars


@pytest.fixture
def context(tmp_path_factory):
    def context(market, universe=None, as_of=DAYS[-1], **kwargs):
        data_dir = tmp_path_factory.mktemp("store")
        land_all(data_dir, market)
        return Context(BulkReader(market, "assumed", data_dir), as_of, universe or tuple(market), **kwargs)
    return context


def test_momentum_is_the_12_month_return_without_the_latest_month(context):
    ctx = context({"UP": steady(0.001, recent=-0.02), "DOWN": steady(-0.001, recent=0.02)})
    scores = ctx.features(["momentum_12_1"])["momentum_12_1"]
    # From 252 to 21 bars ago is 231 days of growth.
    assert scores["UP"] == pytest.approx(1.001**231 - 1)
    assert scores["DOWN"] == pytest.approx(0.999**231 - 1)


def test_momentum_includes_dividends_and_ignores_splits(context):
    plain = steady(0.001)
    split = [dict(b) for b in plain]
    for b in split[150:]:
        b.update({c: b[c] / 4 for c in ("open", "high", "low", "close")})
    split[150]["splitFactor"] = 4
    paid = [dict(b) for b in plain]
    paid[150]["divCash"] = 5.0
    scores = context({"PLAIN": plain, "SPLIT": split, "PAID": paid}).features(["momentum_12_1"])["momentum_12_1"]
    assert scores["SPLIT"] == pytest.approx(scores["PLAIN"])
    assert scores["PAID"] > scores["PLAIN"] + 0.03


def test_momentum_holds_the_strongest(context):
    market = {"A": steady(0.001), "B": steady(0.003), "C": steady(-0.001), "D": steady(0.002)}
    targets = decide(momentum(2), context(market))
    assert targets.weights == {"B": 0.5, "D": 0.5}
    assert targets.notes["B"].startswith("momentum_12_1 +")


def test_short_history_gets_no_score(context):
    market = {"OLD": steady(0.001), "NEW": steady(0.01, DAYS[-100:])}
    ctx = context(market)
    assert math.isnan(ctx.features(["momentum_12_1"]).loc["NEW", "momentum_12_1"])
    # One of two slots is filled; the other half stays in cash.
    assert decide(momentum(2), ctx).weights == {"OLD": 0.5}


def test_momentum_keeps_holdings_when_nothing_can_be_ranked(context):
    market = {"A": steady(0.001), "B": steady(0.002)}
    assert decide(momentum(1), context(market, as_of=DAYS[251])) is None
    # One more bar makes a full year.
    assert decide(momentum(1), context(market, as_of=DAYS[252])).weights == {"B": 1.0}
    # Before any bar at all.
    assert decide(momentum(1), context(market, as_of="2021-06-01")) is None


def test_a_symbol_without_a_bar_on_the_compared_date_gets_no_score(context):
    gap = steady(0.002)
    del gap[-22]
    scores = context({"A": steady(0.001), "GAP": gap}).features(["momentum_12_1"])["momentum_12_1"]
    assert scores["A"] == pytest.approx(1.001**231 - 1) and math.isnan(scores["GAP"])


def test_top_n():
    scores = pd.Series({"B": 1.0, "A": 1.0, "C": 2.0, "D": float("nan")})
    assert top_n(scores, 2) == {"C": 0.5, "A": 0.5}
    assert top_n(scores, 5) == {"C": 0.2, "A": 0.2, "B": 0.2}
    with pytest.raises(ValueError):
        top_n(scores, 0)


@pytest.mark.parametrize("weights", [{"A": -0.1}, {"A": float("nan")}, {"A": float("inf")}, {"A": 0.6, "B": 0.5}])
def test_impossible_weights_are_refused(weights):
    with pytest.raises(ValueError):
        Targets(weights)


def test_full_and_empty_weights_are_allowed():
    assert sum(Targets({s: 1 / 3 for s in "ABC"}).weights.values()) == pytest.approx(1)
    assert Targets({}).weights == {}


def test_targets_and_context_are_read_only(context):
    targets = Targets({"A": 0.5})
    ctx = context({"A": steady(0.001)}, weights={"A": 0.2})
    for weights in (targets.weights, ctx.weights):
        with pytest.raises(TypeError):
            weights["A"] = 1.0
    with pytest.raises(AttributeError):
        ctx.as_of = DAYS[0]


def test_decisions_outside_the_rules_are_refused(context):
    class Fixed:
        name = "fixed"

        def __init__(self, answer):
            self.answer = answer

        def decide(self, ctx):
            return self.answer

    # SPY can be read, as a benchmark, but not held.
    ctx = context({"A": steady(0.001), "SPY": steady(0.001)}, universe=("A",))
    assert len(ctx.bars(["SPY"], lookback=5)) == 5
    with pytest.raises(ValueError, match="outside the universe: SPY"):
        decide(Fixed(Targets({"SPY": 0.5})), ctx)
    with pytest.raises(TypeError, match="returned dict"):
        decide(Fixed({"A": 0.5}), ctx)
    assert decide(Fixed(None), ctx) is None


def test_unknown_feature_is_an_error(context):
    with pytest.raises(KeyError, match="nonsense"):
        context({"A": steady(0.001)}).features(["nonsense"])
