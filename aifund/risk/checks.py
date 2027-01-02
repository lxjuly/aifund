"""Check a whole list of orders against the account it would leave behind.

Checking each order on its own is not enough: five buys of $100 each pass a $300 cap.
"""

import math
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace

from tradingagents.execution.schemas import AccountSnapshot, OrderRequest, PositionSnapshot

from .profiles import RiskProfile

ROUNDING = 1e-9


@dataclass
class Check:
    """What the risk check decided about one order."""

    order: OrderRequest
    qty: float = 0.0  # shares allowed; 0 means blocked
    reasons: list[str] = field(default_factory=list)  # empty if the order passed unchanged

    @property
    def approved(self) -> OrderRequest | None:
        return replace(self.order, qty=self.qty) if self.qty > 0 else None


def check_orders(
    orders: Iterable[OrderRequest],
    account: AccountSnapshot,
    positions: Iterable[PositionSnapshot],
    prices: Mapping[str, float],
    profile: RiskProfile,
    allowed: Collection[str],
) -> list[Check]:
    """One Check per order, in the same sequence. Too large is trimmed, not allowed is blocked.

    Sells are applied first, so the buys are checked against the room they free up. If the
    buys together need more than there is, all of them shrink by the same share.
    """
    checks = [Check(order) for order in orders]
    positions = list(positions)
    if problem := _account_problem(account, positions, profile):
        for check in checks:
            check.reasons.append(problem)
        return checks

    shares = {p.symbol: p.qty for p in positions}
    values = {p.symbol: p.market_value for p in positions}
    cash = account.cash

    usable = []
    for check in checks:
        if problem := _order_problem(check.order, prices, allowed):
            check.reasons.append(problem)
        else:
            usable.append(check)

    def trim(check: Check, limit: float, reason: str) -> None:
        """`limit` is in shares."""
        limit = max(limit, 0.0)
        if check.qty > limit * (1 + ROUNDING):
            check.reasons.append(reason)
            check.qty = limit

    for check in (c for c in usable if c.order.side == "sell"):
        symbol, price = check.order.symbol, prices[check.order.symbol]
        check.qty = check.order.qty
        trim(check, shares.get(symbol, 0.0), "more than held")
        trim(check, profile.max_order_usd / price, f"over ${profile.max_order_usd:,.0f} per order")
        if check.qty > 0:
            sold = min(check.qty / shares[symbol], 1.0) * values[symbol]
            shares[symbol] -= check.qty
            values[symbol] -= sold
            cash += sold

    buys = [c for c in usable if c.order.side == "buy"]
    bought: dict[str, float] = {}  # dollars
    for check in buys:
        symbol, price = check.order.symbol, prices[check.order.symbol]
        check.qty = check.order.qty
        trim(check, profile.max_order_usd / price, f"over ${profile.max_order_usd:,.0f} per order")
        room = profile.max_position * account.equity - values.get(symbol, 0.0) - bought.get(symbol, 0.0)
        trim(check, room / price, f"over {profile.max_position:.0%} of equity in one symbol")
        bought[symbol] = bought.get(symbol, 0.0) + check.qty * price

    total = sum(bought.values())
    for room, reason in (
        (profile.max_exposure * account.equity - sum(values.values()), f"over {profile.max_exposure:.0%} of equity in total"),
        (cash, "not enough cash"),
    ):
        room = max(room, 0.0)
        if total > room * (1 + ROUNDING):
            for check in (c for c in buys if c.qty > 0):
                trim(check, check.qty * room / total, reason)
            total = room
    return checks


def _account_problem(account, positions, profile) -> str | None:
    if not (math.isfinite(account.equity) and account.equity > 0 and math.isfinite(account.cash)):
        return "the account value is unknown or not positive"
    if account.pattern_day_trader and profile.block_pattern_day_trader:
        return "the account is flagged as a pattern day trader"
    for p in positions:
        if p.side != "long" or not (p.qty >= 0 and math.isfinite(p.market_value) and p.market_value >= 0):
            return f"the {p.symbol} position is short or has no clear value"
    return None


def _order_problem(order: OrderRequest, prices, allowed) -> str | None:
    if order.symbol not in allowed:
        return f"{order.symbol} is not allowed"
    if order.side not in ("buy", "sell"):
        return f"unknown side {order.side!r}"
    if order.qty is None or not (math.isfinite(order.qty) and order.qty > 0):
        return "the order needs a positive number of shares"
    price = prices.get(order.symbol)
    if price is None or not (math.isfinite(price) and price > 0):
        return f"no price known for {order.symbol}"
    return None
