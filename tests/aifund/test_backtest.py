import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import pytest

from aifund.backtest import Settings, run
from aifund.portfolio import rebalance
from aifund.risk import PAPER
from aifund.strategies import ScoreStrategy, Targets, momentum
from llm_trading import get_actions, get_data

sys.path.insert(0, str(Path(__file__).parent))
from market import SYMBOLS, bar, land_all, random_walks, weekdays  # noqa: E402

DAYS = weekdays(date(2022, 1, 3), 420)
# Invented volumes are tiny, so the size limit is off unless a test is about it.
FREE = dict(slippage_bps=0.0, max_participation=1e9)


class Always:
    """The same weights at every decision, or only at the first one."""

    name = "always"

    def __init__(self, weights, once=False):
        self.weights, self.once, self.asked = weights, once, []

    def decide(self, ctx):
        self.asked.append(ctx)
        return None if self.once and len(self.asked) > 1 else Targets(self.weights)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("store")
    land_all(data_dir, random_walks(DAYS))
    return data_dir


def settings(**kwargs):
    return Settings(**{"start": DAYS[0], "end": DAYS[-1], **FREE, **kwargs})


def land_closes(tmp_path, **closes):
    """Each list holds one price per day; None means no bar."""
    land_all(tmp_path, {s: [bar(d, p) for d, p in zip(DAYS, prices) if p] for s, prices in closes.items()})
    return DAYS[: max(map(len, closes.values()))]


def test_buy_and_hold_matches_a_calculation_by_hand(store):
    """The hand calculation uses only the stored bars and actions, no pipeline code."""
    result = run(Always({"AAA": 1.0}, once=True), ["AAA"], settings(schedule="daily"), data_dir=store)
    bars = get_data("AAA", DAYS[-1], "assumed", store).to_pylist()
    actions = defaultdict(list)
    for a in get_actions("AAA", DAYS[-1], "assumed", store).to_pylist():
        actions[a["ex_date"]].append(a)
    # Decided on the first close, bought at the second open.
    wanted = 100_000 / bars[0]["close"]
    shares = min(wanted, 100_000 / bars[1]["open"])
    cash = 100_000 - shares * bars[1]["open"]
    expected = [100_000, cash + shares * bars[1]["close"]]
    for b in bars[2:]:
        for a in sorted(actions[b["date"]], key=lambda a: a["action_type"] != "split"):
            if a["action_type"] == "split":
                shares *= a["value"]
            else:
                cash += shares * a["value"]
        expected.append(cash + shares * b["close"])
    assert result.equity["equity"].tolist() == pytest.approx(expected, rel=1e-12)
    assert {e.kind for e in result.events} == {"split", "dividend"}


def test_every_dollar_is_accounted_for(store):
    """Rebuild each day from the fills and events alone, with costs on."""
    result = run(momentum(2), SYMBOLS, settings(slippage_bps=10, commission_per_share=0.01), data_dir=store)
    closes = defaultdict(dict)
    for s in SYMBOLS:
        for b in get_data(s, DAYS[-1], "assumed", store).to_pylist():
            closes[b["date"]][s] = b["close"]
    cash, shares = 100_000.0, defaultdict(float)
    for day, row in result.equity.iterrows():
        for e in (e for e in result.events if e.day == day):
            cash += e.cash
            shares[e.symbol] *= e.value if e.kind == "split" else 1
        for f in (f for f in result.fills if f.day == day):
            sign = 1 if f.side == "buy" else -1
            cash -= sign * f.qty * f.price + f.commission
            shares[f.symbol] += sign * f.qty
        assert row["cash"] == pytest.approx(cash, abs=1e-6) and row["cash"] >= 0
        assert row["holdings"] == pytest.approx(sum(q * closes[day][s] for s, q in shares.items()), abs=1e-6)
        assert row["equity"] == pytest.approx(row["cash"] + row["holdings"])
    assert len(result.fills) > 10 and {e.kind for e in result.events} == {"split", "dividend"}
    assert result.costs > 0


def test_nothing_fills_before_the_next_trading_day(store):
    result = run(momentum(2), SYMBOLS, settings(), data_dir=store)
    following = dict(zip(DAYS, DAYS[1:]))
    assert result.fills
    for fill in result.fills:
        assert fill.day == following[date.fromisoformat(fill.client_order_id.split(":")[0])]


def test_rewriting_the_future_changes_nothing_before_it(store, tmp_path):
    cutoff = DAYS[360]
    market = random_walks(DAYS)
    for bars in market.values():
        for b in bars[361:]:
            b.update(open=7.0, high=900.0, low=1.0, close=444.0, splitFactor=3, divCash=2.0)
    land_all(tmp_path, market)
    real, wrecked = (run(momentum(2), SYMBOLS, settings(), data_dir=d) for d in (store, tmp_path))
    assert real.equity.loc[:cutoff].equals(wrecked.equity.loc[:cutoff])
    assert not real.equity.equals(wrecked.equity)
    decided = [d for d in real.targets if d <= cutoff]
    assert [real.targets[d] for d in decided] == [wrecked.targets[d] for d in decided]
    assert any(f.day <= cutoff for f in real.fills)


def test_holding_cash_changes_nothing(store):
    result = run(Always({}), SYMBOLS, settings(slippage_bps=50), data_dir=store)
    assert set(result.equity["equity"]) == {100_000.0} and not result.orders


def test_no_decision_keeps_the_holdings_but_empty_weights_sell_them(tmp_path):
    days = land_closes(tmp_path, A=[10.0] * 8)

    class Script(Always):
        def decide(self, ctx):
            self.asked.append(ctx)
            return [Targets({"A": 0.5}), None, None, Targets({}), None, None, None][len(self.asked) - 1]

    script = Script({})
    result = run(script, ["A"], settings(end=days[-1], schedule="daily"), data_dir=tmp_path)
    assert result.equity["holdings"].tolist() == pytest.approx([0, 50_000, 50_000, 50_000, 0, 0, 0, 0])
    # The strategy is told what it holds.
    assert [dict(c.weights) for c in script.asked[:5]] == [{}, {"A": 0.5}, {"A": 0.5}, {"A": 0.5}, {}]


def test_decisions_come_on_the_last_trading_day_of_each_period(store):
    def asked(schedule):
        strategy = Always({})
        run(strategy, SYMBOLS, settings(schedule=schedule), data_dir=store)
        return [c.as_of.date() for c in strategy.asked]

    assert asked("monthly")[:3] == [date(2022, 1, 31), date(2022, 2, 28), date(2022, 3, 31)]
    assert all(d.weekday() == 4 for d in asked("weekly"))
    # Nothing could fill after the final day, so it is not asked then.
    assert asked("daily") == DAYS[:-1]
    with pytest.raises(ValueError, match="schedule"):
        asked("hourly")


def test_a_missing_bar_cancels_and_a_dead_stock_is_written_off(tmp_path):
    days = land_closes(tmp_path, A=[10.0] * 12, B=[10.0] * 3)
    result = run(Always({"B": 1.0}, once=True), ["A", "B"], settings(end=days[-1], schedule="daily"), data_dir=tmp_path)
    assert result.equity["equity"].tolist() == pytest.approx([100_000] * 8 + [70_000] * 4)
    assert [(e.kind, e.day) for e in result.events] == [("written_off", days[8])]


def test_orders_are_limited_by_volume(tmp_path):
    days = land_closes(tmp_path, A=[10.0] * 4)  # 1000 shares a day
    result = run(Always({"A": 1.0}), ["A"],
                 settings(end=days[-1], schedule="daily", max_participation=0.01), data_dir=tmp_path)
    assert [f.qty for f in result.fills] == [10, 10, 10]


def test_start_and_end_are_respected(store):
    result = run(Always({"AAA": 1.0}), SYMBOLS, settings(start=DAYS[50], end=DAYS[80]), data_dir=store)
    assert (result.equity.index[0], result.equity.index[-1]) == (DAYS[50], DAYS[80])
    with pytest.raises(LookupError):
        run(Always({}), SYMBOLS, settings(start=date(2030, 1, 1), end=date(2030, 2, 1)), data_dir=store)


def test_the_result_records_how_it_was_made(store):
    result = run(ScoreStrategy("m", "momentum_12_1", 1), SYMBOLS, settings(), data_dir=store)
    assert (result.strategy, result.universe, result.mode) == ("m", SYMBOLS, "assumed")
    assert result.settings.slippage_bps == 0 and len(result.fills_frame()) == len(result.fills)


def test_the_risk_profile_limits_a_backtest(store):
    result = run(momentum(2), SYMBOLS, settings(risk=PAPER), data_dir=store)
    assert result.settings.risk.name == "paper" and result.fills
    # Orders are sized at the close before the fill, so an overnight move adds a little.
    assert max(f.qty * f.price for f in result.fills) < 115
    trimmed = [c for checks in result.checks.values() for c in checks if c.reasons]
    assert trimmed and all(c.qty < c.order.qty for c in trimmed)


def test_research_limits_hold_a_full_portfolio(store):
    result = run(Always({s: 0.25 for s in SYMBOLS}), SYMBOLS, settings(), data_dir=store)
    invested = result.equity["holdings"] / result.equity["equity"]
    assert invested.iloc[-1] > 0.97 and invested.max() <= 1 + 1e-9


# Rebalancing

def orders(targets, shares, prices, **kwargs):
    made = rebalance(targets, shares, 1000.0, prices, kwargs.pop("volumes", {}), order_prefix="d", **kwargs)
    return {(o.symbol, o.side): o.qty for o in made}


def test_rebalance_trades_the_difference():
    made = orders({"A": 0.5, "B": 0.5}, {"A": 80, "C": 3}, {"A": 10, "B": 20, "C": 1})
    assert made == {("A", "sell"): 30, ("B", "buy"): 25, ("C", "sell"): 3}


def test_rebalance_skips_small_trades_but_not_small_exits():
    assert orders({"A": 0.5}, {"A": 49.8}, {"A": 10}) == {}
    assert orders({}, {"A": 0.01}, {"A": 10}) == {("A", "sell"): 0.01}


def test_rebalance_caps_size_both_ways():
    volumes = {"A": 1000, "B": 1000}
    assert orders({"A": 1.0}, {"B": 90}, {"A": 1, "B": 1}, volumes=volumes) == {("A", "buy"): 10, ("B", "sell"): 10}


def test_rebalance_needs_a_price():
    with pytest.raises(LookupError, match="no price known for A"):
        orders({"A": 1.0}, {}, {})
