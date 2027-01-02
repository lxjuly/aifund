"""What the pipeline needs from any broker, simulated or real."""

from dataclasses import dataclass
from typing import Literal, Protocol

from tradingagents.execution.schemas import AccountSnapshot, OrderRequest, PositionSnapshot


@dataclass
class OrderStatus:
    client_order_id: str
    symbol: str
    side: Literal["buy", "sell"]
    qty: float
    state: Literal["queued", "filled", "partial", "cancelled"] = "queued"
    filled_qty: float = 0.0
    price: float | None = None
    reason: str = ""


class Broker(Protocol):
    def get_account(self) -> AccountSnapshot: ...

    def get_positions(self) -> list[PositionSnapshot]: ...

    def submit_order(self, order: OrderRequest) -> OrderStatus:
        """Sending the same client_order_id again returns the first order's status."""
        ...

    def get_order(self, client_order_id: str) -> OrderStatus: ...
