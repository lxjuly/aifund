"""Turn target weights into orders."""

from collections.abc import Mapping

from tradingagents.execution.schemas import OrderRequest


def rebalance(
    targets: Mapping[str, float],
    shares: Mapping[str, float],
    equity: float,
    prices: Mapping[str, float],
    volumes: Mapping[str, float],
    *,
    order_prefix: str,
    min_trade: float = 0.005,
    max_participation: float = 0.01,
) -> list[OrderRequest]:
    """Orders, in shares, that move the holdings to the targets.

    prices:   latest known raw close.
    volumes:  average daily shares traded; an order takes at most `max_participation`
              of it and the rest is dropped.
    min_trade: trades below this share of equity are skipped, except full exits.
    """
    orders = []
    for symbol in sorted(set(targets) | set(shares)):
        target, held = targets.get(symbol, 0.0), shares.get(symbol, 0.0)
        if target == 0:
            change = -held
        elif symbol not in prices:
            raise LookupError(f"no price known for {symbol}")
        else:
            change = target * equity / prices[symbol] - held
            if abs(change) * prices[symbol] < min_trade * equity:
                continue
        if symbol in volumes:
            limit = max_participation * volumes[symbol]
            change = max(-limit, min(limit, change))
        if change:
            side = "buy" if change > 0 else "sell"
            orders.append(OrderRequest(
                symbol, side, qty=abs(change), client_order_id=f"{order_prefix}:{symbol}:{side}"
            ))
    return orders
