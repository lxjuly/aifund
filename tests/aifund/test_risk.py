import math
import random
from dataclasses import replace

import pytest

from aifund.brokers import SimulatedBroker
from aifund.risk import PAPER, RESEARCH, RiskProfile, check_orders, place_orders
from tradingagents.execution.kill_switch import KillSwitch
from tradingagents.execution.risk_policy import RiskPolicyConfig
from tradingagents.execution.schemas import AccountSnapshot, OrderRequest, PositionSnapshot

PRICE = 10.0
SYMBOLS = "ABCDE"


def order(side, symbol, qty):
    return OrderRequest(symbol, side, qty=qty, client_order_id=f"{side}{symbol}")


def check(orders, held=None, profile=RESEARCH, equity=1000.0, prices=None, allowed=SYMBOLS, **account):
    held = held or {}
    cash = account.pop("cash", equity - sum(held.values()) * PRICE)
    positions = [PositionSnapshot(s, q, q * PRICE) for s, q in held.items()]
    return check_orders(orders, AccountSnapshot(equity, cash, cash, **account), positions,
                        prices or dict.fromkeys(SYMBOLS, PRICE), profile, allowed)


def quantities(checks):
    return [round(c.qty, 9) for c in checks]


def test_five_buys_cannot_pass_the_cap_together():
    """$500 in total against a $300 cap. Each buy alone is within every limit."""
    checks = check([order("buy", s, 10) for s in SYMBOLS], profile=PAPER)
    assert sum(c.qty for c in checks) * PRICE == pytest.approx(300)
    assert quantities(checks) == [6] * 5  # shared equally, not first come first served
    assert all("30% of equity in total" in c.reasons[0] for c in checks)


def test_what_is_already_held_counts():
    checks = check([order("buy", "B", 10), order("buy", "C", 10)], {"A": 25}, PAPER)
    assert sum(c.qty for c in checks) * PRICE == pytest.approx(50)
    # At the cap nothing more can be bought.
    (blocked,) = check([order("buy", "B", 10)], {"A": 30}, PAPER)
    assert blocked.approved is None and blocked.reasons


def test_one_symbol_is_capped_including_what_is_held():
    (bought,) = check([order("buy", "A", 10)], {"A": 4}, PAPER)
    assert bought.qty == pytest.approx(6)
    # Splitting it into two orders does not help.
    assert quantities(check([order("buy", "A", 6), order("buy", "A", 6)], {"A": 4}, PAPER)) == [6, 0]


def test_order_size_is_capped_for_sells_too():
    checks = check([order("sell", "A", 30), order("buy", "B", 50)], {"A": 30}, PAPER, equity=10_000)
    assert quantities(checks) == [10, 10]
    assert all(c.reasons == ["over $100 per order"] for c in checks)


def test_sells_make_room_for_buys():
    # Fully invested: switching from A to B needs the sale, wherever it is in the list.
    orders = [order("buy", "B", 100), order("sell", "A", 100)]
    assert quantities(check(orders, {"A": 100})) == [100, 100]
    assert quantities(check(orders[:1], {"A": 100})) == [0]


def test_no_shorting_and_no_leverage():
    assert quantities(check([order("sell", "A", 9), order("sell", "A", 9), order("sell", "B", 1)], {"A": 10})) == [9, 1, 0]
    assert sum(quantities(check([order("buy", s, 50) for s in "ABC"]))) == pytest.approx(100)
    # Cash can be lower than equity suggests, for example while a sale settles.
    (short_of_cash,) = check([order("buy", "A", 100)], cash=200.0)
    assert short_of_cash.qty == pytest.approx(20) and short_of_cash.reasons == ["not enough cash"]
    for limit in (1.5, 0, math.nan):
        with pytest.raises(ValueError):
            replace(RESEARCH, max_exposure=limit)


def test_an_order_within_the_limits_is_untouched():
    request = order("buy", "A", 12.5)
    (passed,) = check([request])
    assert passed.approved == request and passed.reasons == []


@pytest.mark.parametrize("bad, reason", [
    (order("buy", "Z", 1), "Z is not allowed"),
    (order("buy", "A", -1), "positive number"),
    (order("buy", "A", math.nan), "positive number"),
    (OrderRequest("A", "buy", notional_usd=50.0), "positive number"),
    (order("short", "A", 1), "unknown side"),
])
def test_unclear_orders_are_blocked_without_hurting_the_others(bad, reason):
    checks = check([bad, order("buy", "B", 1)])
    assert checks[0].approved is None and reason in checks[0].reasons[0]
    assert checks[1].qty == 1


@pytest.mark.parametrize("price", [None, 0.0, -1.0, math.nan, math.inf])
def test_no_price_means_no_trade(price):
    (blocked,) = check([order("buy", "A", 1)], prices={"A": price} if price is not None else {"B": 1.0})
    assert blocked.approved is None and "no price" in blocked.reasons[0]


@pytest.mark.parametrize("account", [dict(equity=0.0), dict(equity=math.nan), dict(cash=math.nan),
                                     dict(pattern_day_trader=True)])
def test_an_unclear_account_blocks_everything(account):
    assert all(c.approved is None and c.reasons for c in check([order("buy", "A", 1), order("buy", "B", 1)], **account))


def test_a_short_position_blocks_everything():
    short = PositionSnapshot("B", -5, -50.0, "short")
    (blocked,) = check_orders([order("buy", "A", 1)], AccountSnapshot(1000, 1000, 1000), [short], {"A": 1.0}, RESEARCH, "AB")
    assert blocked.approved is None


def test_paper_uses_the_same_limits_as_the_llm_runner():
    llm = RiskPolicyConfig()
    assert (PAPER.max_order_usd, PAPER.max_position, PAPER.max_exposure) == (
        llm.max_notional_per_trade_usd, llm.max_portfolio_allocation_pct, llm.max_total_exposure_pct)


def test_random_lists_never_break_a_limit():
    """Replays what was approved with plain arithmetic, then compares with the limits."""
    rng = random.Random(11)
    trimmed = 0
    for _ in range(3000):
        prices = {s: rng.uniform(1, 400) for s in SYMBOLS}
        shares = {s: rng.uniform(0, 30) for s in SYMBOLS if rng.random() < 0.6}
        before = {s: q * prices[s] for s, q in shares.items()}
        cash = rng.uniform(0, 20_000)
        equity = cash + sum(before.values())
        profile = RiskProfile("any", rng.choice([100, 2000, math.inf]), rng.uniform(0.05, 1), rng.uniform(0.05, 1))
        orders = [order(rng.choice(["buy", "sell"]), rng.choice(SYMBOLS), rng.uniform(0.01, 60)) for _ in range(rng.randint(1, 8))]
        checks = check_orders(orders, AccountSnapshot(equity, cash, cash),
                              [PositionSnapshot(s, q, before[s]) for s, q in shares.items()], prices, profile, SYMBOLS)
        after, bought = dict(before), set()
        for c in checks:
            assert 0 <= c.qty <= c.order.qty
            assert bool(c.reasons) == (c.qty < c.order.qty)
            value = c.qty * prices[c.order.symbol]
            assert value <= profile.max_order_usd * (1 + 1e-6)
            sign = 1 if c.order.side == "buy" else -1
            after[c.order.symbol] = after.get(c.order.symbol, 0) + sign * value
            cash -= sign * value
            if sign > 0 and c.qty:
                bought.add(c.order.symbol)
        slack = equity * 1e-6
        assert cash >= -slack and min(after.values()) >= -slack
        assert all(after[s] <= profile.max_position * equity + slack for s in bought)
        if bought:
            assert sum(after.values()) <= profile.max_exposure * equity + slack
        trimmed += any(c.reasons for c in checks)
    assert trimmed > 1000


# Sending

class Recorder(SimulatedBroker):
    """Runs `after` once it has received an order."""

    def __init__(self, after=lambda: None):
        super().__init__(1000, slippage_bps=0)
        self.sent, self.after = [], after

    def submit_order(self, request):
        self.sent.append((request.symbol, request.qty))
        self.after()
        return super().submit_order(request)


def place(broker, orders, switch):
    return place_orders(broker, orders, dict.fromkeys(SYMBOLS, PRICE), RESEARCH, SYMBOLS, kill_switch=switch)


def test_only_the_approved_size_is_sent(tmp_path):
    broker = Recorder()
    place(broker, [order("buy", "A", 150), order("buy", "Z", 1)], KillSwitch(tmp_path / "STOP"))
    assert broker.sent == [("A", 100)]


def test_the_kill_switch_stops_a_list_before_and_during(tmp_path):
    switch = KillSwitch(tmp_path / "STOP")
    orders = [order("buy", s, 1) for s in "ABC"]
    during = Recorder(after=lambda: switch.stop("enough"))
    checks = place(during, orders, switch)
    assert during.sent == [("A", 1)]
    assert quantities(checks) == [1, 0, 0] and "enough" in checks[2].reasons[0]

    before = Recorder()
    place(before, orders, switch)
    assert before.sent == [] and before.orders == []


def test_the_kill_switch_must_be_chosen():
    with pytest.raises(TypeError):
        place_orders(Recorder(), [], {}, RESEARCH, SYMBOLS)
