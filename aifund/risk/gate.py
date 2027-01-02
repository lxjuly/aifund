"""The only way from a list of orders to a broker."""

from collections.abc import Collection, Iterable, Mapping

from aifund.brokers import Broker
from tradingagents.execution.kill_switch import KillSwitch
from tradingagents.execution.schemas import OrderRequest

from .checks import Check, check_orders
from .profiles import RiskProfile


def place_orders(
    broker: Broker,
    orders: Iterable[OrderRequest],
    prices: Mapping[str, float],
    profile: RiskProfile,
    allowed: Collection[str],
    *,
    kill_switch: KillSwitch | None,
) -> list[Check]:
    """Check the orders together, then send what is left, sells first.

    `kill_switch` has no default, so that leaving it out is a decision. Only a backtest,
    which cannot reach a real account, should pass None.
    """
    checks = check_orders(orders, broker.get_account(), broker.get_positions(), prices, profile, allowed)
    for check in sorted(checks, key=lambda c: c.order.side != "sell"):
        if check.approved is None:
            continue
        # Asked again before every order, so it also works halfway through a list.
        if kill_switch and (reason := kill_switch.reason()) is not None:
            check.qty = 0.0
            check.reasons.append(f"trading is stopped ({reason})")
            continue
        broker.submit_order(check.approved)
    return checks
