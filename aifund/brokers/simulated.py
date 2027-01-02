"""A broker that fills queued market orders at the next open.

Each trading day is two calls: `open_day` pays out corporate actions and fills the
orders queued before it, then `close_day` values the account. Orders sent in between
or after the close wait for the next `open_day`.
"""

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date
from typing import Literal

from tradingagents.execution.schemas import AccountSnapshot, OrderRequest, PositionSnapshot

from .base import OrderStatus

DUST = 1e-9  # shares


@dataclass(frozen=True)
class Action:
    """New shares per old share for a split, otherwise dollars per share."""

    symbol: str
    kind: Literal["split", "dividend", "spinoff"]
    value: float


@dataclass(frozen=True)
class Fill:
    day: date
    client_order_id: str
    symbol: str
    side: Literal["buy", "sell"]
    qty: float
    price: float  # after slippage
    slippage: float  # dollars lost to slippage
    commission: float  # dollars


@dataclass(frozen=True)
class Event:
    day: date
    symbol: str
    kind: str  # split, dividend, spinoff or written_off
    value: float  # as in Action, or the price received when written off
    cash: float  # dollars added to the account


class SimulatedBroker:
    """Long only, cash only, fractional shares allowed."""

    def __init__(
        self,
        cash: float,
        *,
        slippage_bps: float = 5.0,
        commission_per_share: float = 0.0,
        missing_days: int = 5,
        missing_loss: float = 0.30,
    ):
        if cash <= 0:
            raise ValueError("cash must be positive")
        if not 0 <= slippage_bps < 10_000 or commission_per_share < 0 or not 0 <= missing_loss <= 1:
            raise ValueError("costs and losses cannot be negative or exceed everything")
        self.cash = float(cash)
        self.shares: dict[str, float] = {}
        self.fills: list[Fill] = []
        self.events: list[Event] = []
        self._slippage = slippage_bps / 10_000
        self._commission = commission_per_share
        self._missing_days = missing_days
        self._missing_loss = missing_loss
        self._last_close: dict[str, float] = {}
        self._days_missing: dict[str, int] = {}
        self._orders: dict[str, OrderStatus] = {}
        self._queued: list[str] = []

    # The broker interface

    def get_account(self) -> AccountSnapshot:
        equity = self.cash + sum(p.market_value for p in self.get_positions())
        return AccountSnapshot(equity=equity, cash=self.cash, buying_power=self.cash, portfolio_value=equity)

    def get_positions(self) -> list[PositionSnapshot]:
        return [
            PositionSnapshot(symbol, qty, qty * self._last_close[symbol])
            for symbol, qty in sorted(self.shares.items())
        ]

    def submit_order(self, order: OrderRequest) -> OrderStatus:
        if not order.client_order_id:
            raise ValueError("an order needs a client_order_id")
        if order.client_order_id in self._orders:
            return self.get_order(order.client_order_id)
        if order.qty is None or not order.qty > 0:
            raise ValueError("the simulated broker needs a positive number of shares")
        status = OrderStatus(order.client_order_id, order.symbol, order.side, float(order.qty))
        self._orders[status.client_order_id] = status
        self._queued.append(status.client_order_id)
        return replace(status)

    def get_order(self, client_order_id: str) -> OrderStatus:
        return replace(self._orders[client_order_id])

    @property
    def orders(self) -> list[OrderStatus]:
        return [replace(o) for o in self._orders.values()]

    # Saving and loading, for an account that lives longer than one process

    def state(self) -> dict:
        """Everything but the settings, as plain values for JSON."""
        return {
            "cash": self.cash,
            "shares": dict(self.shares),
            "last_close": dict(self._last_close),
            "days_missing": dict(self._days_missing),
            "orders": [asdict(o) for o in self._orders.values()],
            "queued": list(self._queued),
            "fills": [{**asdict(f), "day": f.day.isoformat()} for f in self.fills],
            "events": [{**asdict(e), "day": e.day.isoformat()} for e in self.events],
        }

    def restore(self, state: dict) -> None:
        self.cash = state["cash"]
        self.shares = dict(state["shares"])
        self._last_close = dict(state["last_close"])
        self._days_missing = dict(state["days_missing"])
        self._orders = {o["client_order_id"]: OrderStatus(**o) for o in state["orders"]}
        self._queued = list(state["queued"])
        self.fills = [Fill(**{**f, "day": date.fromisoformat(f["day"])}) for f in state["fills"]]
        self.events = [Event(**{**e, "day": date.fromisoformat(e["day"])}) for e in state["events"]]

    # The passing of time

    def open_day(self, day: date, opens: Mapping[str, float], actions: Iterable[Action] = ()) -> None:
        """`opens` holds the raw opening price of every symbol that trades today."""
        # A dividend on a split's ex-date is per new share, so splits go first.
        for action in sorted(actions, key=lambda a: a.kind != "split"):
            self._apply(day, action)
        self._fill_queued(day, opens)
        self._sell_what_stopped_trading(day, opens)

    def close_day(self, closes: Mapping[str, float]) -> None:
        """A symbol without a close today keeps its last one."""
        self._last_close.update(closes)

    def _apply(self, day: date, action: Action) -> None:
        held = self.shares.get(action.symbol, 0.0)
        if action.kind != "split":
            cash = held * action.value
            self.cash += cash
            if held:
                self.events.append(Event(day, action.symbol, action.kind, action.value, cash))
            return
        for order_id in self._queued:
            order = self._orders[order_id]
            if order.symbol == action.symbol:
                order.qty *= action.value
        if held:
            self.shares[action.symbol] = held * action.value
            # Keeps the value right if the symbol does not close today.
            self._last_close[action.symbol] /= action.value
            self.events.append(Event(day, action.symbol, "split", action.value, 0.0))

    def _fill_queued(self, day: date, opens: Mapping[str, float]) -> None:
        queued, self._queued = [self._orders[i] for i in self._queued], []
        tradable = []
        for order in queued:
            if order.symbol in opens:
                tradable.append(order)
            else:
                order.state, order.reason = "cancelled", "no bar on the day it should have filled"

        for order in (o for o in tradable if o.side == "sell"):
            self._fill(day, order, min(order.qty, self.shares.get(order.symbol, 0.0)), opens, "more than held")

        buys = [o for o in tradable if o.side == "buy"]
        cost = sum(o.qty * (opens[o.symbol] * (1 + self._slippage) + self._commission) for o in buys)
        scale = min(1.0, max(self.cash, 0.0) / cost) if cost else 1.0
        for order in buys:
            self._fill(day, order, order.qty * scale, opens, "not enough cash")
        if scale < 1:
            self.cash = max(self.cash, 0.0)  # Everything was spent; drop the rounding error.

    def _fill(self, day: date, order: OrderStatus, qty: float, opens: Mapping[str, float], shortfall: str) -> None:
        if qty <= DUST:
            order.state, order.reason = "cancelled", shortfall
            return
        sign = 1 if order.side == "buy" else -1
        price = opens[order.symbol] * (1 + sign * self._slippage)
        commission = qty * self._commission
        self.cash -= sign * qty * price + commission
        self._set_shares(order.symbol, self.shares.get(order.symbol, 0.0) + sign * qty)
        self._last_close.setdefault(order.symbol, opens[order.symbol])
        order.filled_qty, order.price = qty, price
        order.state = "filled" if qty >= order.qty * (1 - 1e-12) else "partial"
        order.reason = "" if order.state == "filled" else shortfall
        self.fills.append(Fill(
            day, order.client_order_id, order.symbol, order.side, qty, price,
            slippage=qty * abs(price - opens[order.symbol]), commission=commission,
        ))

    def _set_shares(self, symbol: str, qty: float) -> None:
        if qty > DUST:
            self.shares[symbol] = qty
        else:
            self.shares.pop(symbol, None)

    def _sell_what_stopped_trading(self, day: date, opens: Mapping[str, float]) -> None:
        for symbol in list(self.shares):
            missing = 0 if symbol in opens else self._days_missing.get(symbol, 0) + 1
            self._days_missing[symbol] = missing
            if missing > self._missing_days:
                price = self._last_close[symbol] * (1 - self._missing_loss)
                cash = self.shares.pop(symbol) * price
                self.cash += cash
                self._days_missing.pop(symbol)
                self.events.append(Event(day, symbol, "written_off", price, cash))
