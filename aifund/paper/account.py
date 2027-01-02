"""A paper account kept in one file."""

import fcntl
import json
import math
import os
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from aifund.backtest import Settings
from aifund.brokers import SimulatedBroker
from aifund.strategies import Strategy

VERSION = 1


class AccountError(RuntimeError):
    """The saved account cannot be used as it is."""


@dataclass
class Account:
    identity: dict  # what is being tested; it may not change halfway
    broker: SimulatedBroker
    cash: float  # at the start
    opened: date
    processed: date | None = None  # the last day whose fills and closes are in
    due: date | None = None  # a decision day that has had no decision yet
    equity: list[dict] = field(default_factory=list)  # one row per day
    decisions: list[dict] = field(default_factory=list)


def identity(strategy: Strategy, universe: tuple[str, ...], settings: Settings) -> dict:
    """In the form it has after a trip through JSON, so that it can be compared."""
    chosen = {k: v for k, v in asdict(settings).items() if k not in ("start", "end", "cash")}
    return json.loads(json.dumps(
        {"strategy": strategy.name, "details": repr(strategy), "universe": universe, "settings": chosen}
    ))


@contextmanager
def locked(folder: Path):
    """Only one run at a time. The lock goes away by itself if the process dies."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AccountError(f"another run is using {folder}") from None
        yield


def load(folder: Path, settings: Settings) -> Account | None:
    try:
        saved = json.loads((folder / "account.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError as error:
        raise AccountError(f"{folder / 'account.json'} is damaged: {error}") from error
    if saved["version"] != VERSION:
        raise AccountError(f"{folder / 'account.json'} was written by another version of this code")
    broker = SimulatedBroker(saved["cash"], **settings.broker)
    broker.restore(saved["broker"])
    account = Account(
        saved["identity"], broker, saved["cash"], date.fromisoformat(saved["opened"]),
        _day(saved["processed"]), _day(saved["due"]), saved["equity"], saved["decisions"],
    )
    _reconcile(account)
    return account


def save(folder: Path, account: Account) -> None:
    """All or nothing: a crash leaves either the old file or the new one."""
    content = {
        "version": VERSION,
        "identity": account.identity,
        "cash": account.cash,
        "opened": account.opened.isoformat(),
        "processed": account.processed and account.processed.isoformat(),
        "due": account.due and account.due.isoformat(),
        "broker": account.broker.state(),
        "equity": account.equity,
        "decisions": account.decisions,
    }
    temp = folder / "account.json.tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(content, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, folder / "account.json")


def _reconcile(account: Account) -> None:
    """The holdings must follow from the recorded fills and events."""
    cash, shares = account.cash, defaultdict(float)
    days = defaultdict(lambda: ([], [], []))
    for e in account.broker.events:
        days[e.day][2 if e.kind == "written_off" else 0].append(e)
    for f in account.broker.fills:
        days[f.day][1].append(f)
    for day in sorted(days):  # in the order the broker does it
        actions, fills, written_off = days[day]
        for e in actions:
            cash += e.cash
            shares[e.symbol] *= e.value if e.kind == "split" else 1
        for f in fills:
            sign = 1 if f.side == "buy" else -1
            cash -= sign * f.qty * f.price + f.commission
            shares[f.symbol] += sign * f.qty
        for e in written_off:
            cash += e.cash
            shares[e.symbol] = 0.0
    held = account.broker.shares
    same = math.isclose(cash, account.broker.cash, rel_tol=1e-9, abs_tol=1e-6) and all(
        math.isclose(shares[s], held.get(s, 0.0), rel_tol=1e-9, abs_tol=1e-6) for s in {*shares, *held}
    )
    if not same:
        raise AccountError("the saved cash or shares do not match the recorded trades; not trading")


def _day(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None
