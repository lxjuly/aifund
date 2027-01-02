"""Replay past days through a strategy and a simulated broker.

A decision made after the close of day D fills at the open of the next trading day.
"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import pandas as pd

from aifund.brokers import Broker, OrderStatus, SimulatedBroker
from aifund.brokers.simulated import Event, Fill
from aifund.portfolio import rebalance
from aifund.risk import RESEARCH, Check, RiskProfile, place_orders
from aifund.strategies import Context, Strategy, Targets, decide
from llm_trading.bulk import BulkReader
from tradingagents.execution.kill_switch import KillSwitch

from .market import load_days

VOLUME_DAYS = 20


@dataclass(frozen=True)
class Settings:
    start: date
    end: date
    cash: float = 100_000.0
    schedule: Literal["daily", "weekly", "monthly"] = "monthly"  # decide on its last trading day
    slippage_bps: float = 5.0  # per side; an assumption until paper fills exist
    commission_per_share: float = 0.0
    min_trade: float = 0.005  # share of equity
    max_participation: float = 0.01  # share of the 20-day average volume
    missing_days: int = 5  # days without a bar before a holding is written off
    missing_loss: float = 0.30  # loss taken when that happens
    risk: RiskProfile = RESEARCH

    @property
    def broker(self) -> dict[str, float]:
        """The settings of the simulated broker."""
        names = ("slippage_bps", "commission_per_share", "missing_days", "missing_loss")
        return {name: getattr(self, name) for name in names}


@dataclass
class Result:
    strategy: str
    universe: tuple[str, ...]
    mode: str  # "assumed" means history was backfilled, not recorded live
    settings: Settings
    equity: pd.DataFrame  # one row per day: cash, holdings, equity
    targets: dict[date, Targets | None]
    checks: dict[date, list[Check]]  # what the risk check did to each order
    orders: list[OrderStatus]
    fills: list[Fill]
    events: list[Event]

    def fills_frame(self) -> pd.DataFrame:
        return pd.DataFrame([asdict(f) for f in self.fills])

    @property
    def costs(self) -> float:
        return sum(f.slippage + f.commission for f in self.fills)


def run(
    strategy: Strategy,
    universe: Iterable[str],
    settings: Settings,
    *,
    reader: BulkReader | None = None,
    data_dir: Path | None = None,
) -> Result:
    """`reader` saves loading the data again. It must come from the same `data_dir`."""
    universe = tuple(universe)
    reader = reader or BulkReader(universe, "assumed", data_dir)
    days = load_days(reader, universe, settings.start, settings.end, data_dir)
    if not days:
        raise LookupError(f"no bars known between {settings.start} and {settings.end}")
    broker = SimulatedBroker(settings.cash, **settings.broker)
    # Nothing could fill after the final day, so there is no decision on it. Looking at the
    # next trading day is not look-ahead: exchange calendars are published years in advance.
    dates = list(days)
    decision_days = {d for d, following in zip(dates, dates[1:]) if ends_period(d, following, settings.schedule)}
    targets, checks, curve = {}, {}, []
    for day, market in days.items():
        broker.open_day(day, market.opens, market.actions)
        broker.close_day(market.closes)
        account = broker.get_account()
        curve.append((day, account.cash, account.equity - account.cash, account.equity))
        if day in decision_days:
            targets[day], checks[day] = decide_and_order(
                strategy, universe, settings, reader, broker, day, kill_switch=None
            )

    return Result(
        strategy.name, universe, reader.mode, settings,
        pd.DataFrame(curve, columns=["date", "cash", "holdings", "equity"]).set_index("date"),
        targets, checks, broker.orders, broker.fills, broker.events,
    )


def decide_and_order(
    strategy: Strategy,
    universe: tuple[str, ...],
    settings: Settings,
    reader: BulkReader,
    broker: Broker,
    day: date,
    *,
    as_of: date | datetime | None = None,
    kill_switch: KillSwitch | None,
) -> tuple[Targets | None, list[Check]]:
    """Ask for a decision after the close of `day` and send the orders it needs.

    Backtests and paper runs both come through here. `as_of` is by default the end of `day`.
    """
    equity = broker.get_account().equity
    positions = broker.get_positions()
    ctx = Context(reader, as_of or day, universe, {p.symbol: p.market_value / equity for p in positions})
    targets = decide(strategy, ctx)
    if targets is None:
        return None, []
    # Sized only from what was known that evening, like the decision itself.
    bars = ctx.bars(lookback=VOLUME_DAYS).groupby(level="ticker")
    prices = bars["close"].last().to_dict()
    orders = rebalance(
        targets.weights,
        {p.symbol: p.qty for p in positions},
        equity,
        prices,
        bars["adj_volume"].mean().to_dict(),
        order_prefix=day.isoformat(),
        min_trade=settings.min_trade,
        max_participation=settings.max_participation,
    )
    return targets, place_orders(broker, orders, prices, settings.risk, universe, kill_switch=kill_switch)


def ends_period(day: date, following: date, schedule: str) -> bool:
    """Whether `day` is the last trading day of its period, given the next trading day."""
    period = {
        "daily": lambda d: d,
        "weekly": lambda d: d.isocalendar()[:2],
        "monthly": lambda d: (d.year, d.month),
    }.get(schedule)
    if period is None:
        raise ValueError(f"unknown schedule: {schedule!r}")
    return period(day) != period(following)
