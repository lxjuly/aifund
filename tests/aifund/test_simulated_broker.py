from datetime import date

import pytest

from aifund.brokers import Action, SimulatedBroker
from tradingagents.execution.schemas import OrderRequest

DAY = date(2024, 1, 2)


def free(cash=1000.0, **kwargs):
    return SimulatedBroker(cash, **{"slippage_bps": 0, **kwargs})


def order(broker, side, symbol, qty, name=None):
    return broker.submit_order(OrderRequest(symbol, side, qty=qty, client_order_id=name or f"{side}{symbol}"))


def holding(shares=10.0, price=100.0, **kwargs):
    """A broker with no cash left and one position in A."""
    broker = free(shares * price, **kwargs)
    order(broker, "buy", "A", shares, "first")
    broker.open_day(DAY, {"A": price})
    broker.close_day({"A": price})
    assert broker.cash == pytest.approx(0) and broker.shares == {"A": shares}
    return broker


def test_orders_wait_for_the_next_open():
    broker = free()
    assert order(broker, "buy", "A", 5).state == "queued"
    assert broker.cash == 1000 and broker.shares == {}
    broker.open_day(DAY, {"A": 20.0})
    broker.close_day({"A": 21.0})
    status = broker.get_order("buyA")
    assert (status.state, status.filled_qty, status.price) == ("filled", 5, 20)
    assert broker.cash == 900
    assert broker.get_account().equity == 900 + 5 * 21


def test_slippage_and_commission_always_cost_money():
    broker = SimulatedBroker(1000, slippage_bps=100, commission_per_share=0.5)
    order(broker, "buy", "A", 10)
    broker.open_day(DAY, {"A": 20.0})
    assert broker.cash == pytest.approx(1000 - 10 * (20.2 + 0.5))
    order(broker, "sell", "A", 10)
    broker.open_day(DAY, {"A": 20.0})
    assert broker.cash == pytest.approx(1000 - 10 * (20.2 + 0.5) + 10 * (19.8 - 0.5))
    assert broker.shares == {}
    assert sum(f.slippage for f in broker.fills) == pytest.approx(4)
    assert sum(f.commission for f in broker.fills) == pytest.approx(10)


def test_sells_pay_for_buys_on_the_same_morning():
    broker = holding()
    order(broker, "buy", "B", 20)
    order(broker, "sell", "A", 10)
    broker.open_day(DAY, {"A": 100.0, "B": 50.0})
    assert broker.shares == {"B": 20} and broker.cash == pytest.approx(0)


def test_short_cash_scales_all_buys_alike():
    broker = SimulatedBroker(1000, slippage_bps=50, commission_per_share=0.1)
    order(broker, "buy", "A", 100)
    order(broker, "buy", "B", 50)
    broker.open_day(DAY, {"A": 10.0, "B": 20.0})
    assert broker.shares["A"] == pytest.approx(2 * broker.shares["B"])
    assert broker.cash == pytest.approx(0, abs=1e-9) and broker.cash >= 0
    assert broker.get_order("buyA").state == "partial"
    assert broker.get_order("buyA").reason == "not enough cash"


def test_cannot_sell_more_than_held():
    broker = holding()
    order(broker, "sell", "A", 15)
    order(broker, "sell", "B", 1)
    broker.open_day(DAY, {"A": 100.0, "B": 5.0})
    assert broker.shares == {} and broker.cash == pytest.approx(1000)
    assert broker.get_order("sellA").state == "partial"
    assert broker.get_order("sellB").state == "cancelled"


@pytest.mark.parametrize(
    "action, price_after, shares, cash",
    [
        (Action("A", "split", 4), 25.0, 40, 0),
        (Action("A", "split", 0.125), 800.0, 1.25, 0),
        (Action("A", "dividend", 3.0), 97.0, 10, 30),
        (Action("A", "spinoff", 20.0), 80.0, 10, 200),
    ],
)
def test_corporate_actions_do_not_change_wealth(action, price_after, shares, cash):
    broker = holding()
    broker.open_day(DAY, {"A": price_after}, [action])
    broker.close_day({"A": price_after})
    assert broker.shares["A"] == pytest.approx(shares) and broker.cash == pytest.approx(cash)
    assert broker.get_account().equity == pytest.approx(1000)
    assert [e.kind for e in broker.events] == [action.kind]


def test_dividend_on_a_split_day_is_per_new_share():
    broker = holding()
    # Listed dividend first, to show that the order does not matter.
    broker.open_day(DAY, {"A": 24.0}, [Action("A", "dividend", 1.0), Action("A", "split", 4)])
    broker.close_day({"A": 24.0})
    assert broker.cash == pytest.approx(40) and broker.get_account().equity == pytest.approx(1000)


def test_a_split_overnight_resizes_queued_orders():
    broker = free()
    order(broker, "buy", "A", 2)
    broker.open_day(DAY, {"A": 25.0}, [Action("A", "split", 4)])
    assert broker.shares == {"A": 8} and broker.cash == pytest.approx(800)
    assert broker.get_order("buyA").state == "filled"


def test_shares_bought_on_the_ex_date_get_no_dividend():
    broker = free()
    order(broker, "buy", "A", 10)
    broker.open_day(DAY, {"A": 50.0}, [Action("A", "dividend", 1.0)])
    assert broker.cash == pytest.approx(500) and broker.events == []


def test_shares_sold_on_the_ex_date_still_get_the_dividend():
    broker = holding()
    order(broker, "sell", "A", 10)
    broker.open_day(DAY, {"A": 99.0}, [Action("A", "dividend", 1.0)])
    assert broker.cash == pytest.approx(1000)


def test_no_bar_cancels_the_order_and_keeps_the_last_price():
    broker = holding()
    order(broker, "sell", "A", 10)
    broker.open_day(DAY, {"B": 1.0})
    broker.close_day({"B": 1.0})
    status = broker.get_order("sellA")
    assert status.state == "cancelled" and "no bar" in status.reason
    assert broker.get_account().equity == pytest.approx(1000)
    # A cancelled order does not come back.
    broker.open_day(DAY, {"A": 100.0})
    assert broker.shares == {"A": 10}


def test_a_stock_that_stops_trading_is_written_off_after_five_days():
    broker = holding(missing_loss=0.3)
    for _ in range(5):
        broker.open_day(DAY, {"B": 1.0})
    assert broker.shares == {"A": 10}
    broker.open_day(DAY, {"B": 1.0})
    assert broker.shares == {} and broker.cash == pytest.approx(700)
    assert broker.events[-1].kind == "written_off"


def test_a_short_gap_is_not_a_write_off():
    broker = holding()
    for _ in range(3):
        for _ in range(5):
            broker.open_day(DAY, {})
        broker.open_day(DAY, {"A": 100.0})
    assert broker.shares == {"A": 10}


def test_the_same_order_twice_trades_once():
    broker = free()
    order(broker, "buy", "A", 5, "same")
    order(broker, "buy", "A", 5, "same")
    broker.open_day(DAY, {"A": 20.0})
    assert order(broker, "buy", "A", 5, "same").state == "filled"
    broker.open_day(DAY, {"A": 20.0})
    assert broker.shares == {"A": 5} and len(broker.fills) == 1


def test_a_status_is_a_copy():
    broker = free()
    order(broker, "buy", "A", 5).qty = 99
    broker.get_order("buyA").qty = 99
    assert broker.get_order("buyA").qty == 5


def test_orders_it_cannot_fill_are_refused():
    broker = free()
    with pytest.raises(ValueError, match="client_order_id"):
        broker.submit_order(OrderRequest("A", "buy", qty=1))
    for bad in (OrderRequest("A", "buy", 100.0, client_order_id="x"), OrderRequest("A", "buy", qty=-1, client_order_id="y"),
                OrderRequest("A", "buy", qty=float("nan"), client_order_id="z")):
        with pytest.raises(ValueError, match="positive number of shares"):
            broker.submit_order(bad)


def test_higher_slippage_never_improves_a_fixed_list_of_trades():
    import random

    rng = random.Random(4)
    prices = [{s: rng.uniform(20, 80) for s in "AB"} for _ in range(60)]
    trades = [(rng.choice("AB"), rng.choice(["buy", "sell"]), rng.uniform(1, 9)) for _ in prices]
    ends = []
    for bps in (0, 5, 10, 20, 100):
        broker = free(1_000_000, slippage_bps=bps)  # enough cash that the trades never differ
        for i, (day, (symbol, side, qty)) in enumerate(zip(prices, trades)):
            order(broker, side, symbol, qty, str(i))
            broker.open_day(DAY, day)
            broker.close_day(day)
        ends.append(broker.get_account().equity)
    assert ends == sorted(ends, reverse=True) and len(set(ends)) == len(ends)
