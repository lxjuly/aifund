"""Bring a paper account up to date and, when one is due, make a decision.

Orders are only placed before the open they will fill at. That holds however late the
run is: days that were missed are worked through, but nothing is decided for them.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from aifund.backtest import Settings, decide_and_order, ends_period, load_days
from aifund.brokers import OrderStatus, SimulatedBroker
from aifund.brokers.simulated import Event, Fill
from aifund.calendar import last_published, next_session, opening
from aifund.risk import Check
from aifund.strategies import Strategy
from llm_trading.bulk import BulkReader
from tradingagents.execution.kill_switch import KillSwitch

from .account import Account, AccountError, identity, load, locked, save


class StalePrices(RuntimeError):
    """The store lacks bars that should be there by now."""


@dataclass
class Outcome:
    """What one run did. `broker` shows the account afterwards."""

    day: date  # the newest day worked through
    broker: SimulatedBroker
    opened: bool  # the account was created by this run
    days: int  # how many new days were worked through
    note: str  # about the decision
    fills: list[Fill] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    orders: list[OrderStatus] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)


def run_day(
    folder: Path,
    strategy: Strategy,
    universe: tuple[str, ...],
    settings: Settings,
    *,
    now: datetime,
    reader: BulkReader,
    data_dir: Path | None,
    kill_switch: KillSwitch,
) -> Outcome:
    """Safe to run any number of times. `settings.start` and `settings.end` are not used.

    Everything is saved in one step at the end, so a run that fails has done nothing.
    """
    today = last_published(now)
    _require_fresh(reader, universe, now, today)
    with locked(folder):
        who = identity(strategy, universe, settings)
        account = load(folder, settings)
        opened = account is None
        if opened:
            account = Account(who, SimulatedBroker(settings.cash, **settings.broker), settings.cash, today)
        elif account.identity != who:
            raise AccountError(f"the account in {folder} was opened with other settings")
        elif account.processed > today:
            raise AccountError(f"the account is already at {account.processed}, after {today}; is the clock right?")

        broker = account.broker
        fills, events = len(broker.fills), len(broker.events)
        start = account.opened if opened else account.processed + timedelta(days=1)
        days = load_days(reader, universe, start, today, data_dir, as_of=now)
        for day, market in days.items():
            broker.open_day(day, market.opens, market.actions)
            broker.close_day(market.closes)
            snapshot = broker.get_account()
            account.equity.append({"date": day.isoformat(), "cash": snapshot.cash, "equity": snapshot.equity})
            if ends_period(day, next_session(day), settings.schedule):
                account.due = day
        account.processed = today

        outcome = Outcome(today, broker, opened, len(days), "", broker.fills[fills:], broker.events[events:])
        _decide_if_due(account, outcome, strategy, universe, settings, now, reader, kill_switch)
        save(folder, account)
    return outcome


def _decide_if_due(account, outcome, strategy, universe, settings, now, reader, kill_switch) -> None:
    today = outcome.day
    opens = opening(next_session(today))
    if account.due is None:
        outcome.note = f"No decision due. The next one is after the close on {_next_decision(today, settings.schedule)}."
        return
    if (reason := kill_switch.reason()) is not None:
        outcome.note = f"A decision is due, but trading is stopped ({reason})."
        return
    if now >= opens:
        outcome.note = (
            f"A decision is due, but the market already opened on {opens:%Y-%m-%d}. "
            "Run again tonight, after 20:30 New York time."
        )
        return
    known = {o.client_order_id for o in account.broker.orders}
    targets, checks = decide_and_order(
        strategy, universe, settings, reader, account.broker, today, as_of=now, kill_switch=kill_switch
    )
    late = f", for the missed decision of {account.due}" if account.due != today else ""
    account.decisions.append({
        "day": today.isoformat(),
        "due": account.due.isoformat(),
        "made_at": now.isoformat(),
        "weights": None if targets is None else dict(targets.weights),
        "notes": None if targets is None else dict(targets.notes),
        "risk": [
            {"order": c.order.client_order_id, "asked": c.order.qty, "allowed": c.qty, "reasons": c.reasons}
            for c in checks if c.reasons
        ],
    })
    account.due = None
    outcome.checks = checks
    outcome.orders = [o for o in account.broker.orders if o.client_order_id not in known]
    outcome.note = (
        f"Decided{late}: keep the current holdings." if targets is None
        else f"Decided{late}. Orders fill at the open on {opens:%Y-%m-%d}."
    )


def _require_fresh(reader: BulkReader, universe: tuple[str, ...], now: datetime, today: date) -> None:
    stamps = reader.read(universe, now, lookback=1).index
    newest = {symbol: stamp.date() for symbol, stamp in stamps}
    behind = [f"{s} ({newest.get(s, 'nothing')})" for s in universe if s not in newest or newest[s] < today]
    if behind:
        raise StalePrices(f"prices for {today} are missing, newest: {', '.join(behind)}")


def _next_decision(day: date, schedule: str) -> date:
    day = next_session(day)
    while not ends_period(day, next_session(day), schedule):
        day = next_session(day)
    return day
