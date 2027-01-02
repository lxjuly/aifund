"""The one interface every strategy implements: a Context in, Targets out."""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from types import MappingProxyType
from typing import Protocol

import pandas as pd

from aifund.features import compute
from llm_trading.bulk import BulkReader
from llm_trading.read import parse_as_of

ROUNDING = 1e-9


@dataclass(frozen=True)
class Targets:
    """The share of equity to hold in each symbol. Long only, no leverage.

    A symbol left out means zero, and whatever is not allocated stays in cash, so
    empty weights mean "sell everything".
    """

    weights: Mapping[str, float]
    notes: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self):
        for symbol, weight in self.weights.items():
            if not math.isfinite(weight) or weight < 0:
                raise ValueError(f"{symbol}: weight must be a number of at least 0, not {weight}")
        if (total := sum(self.weights.values())) > 1 + ROUNDING:
            raise ValueError(f"weights add up to {total:.4f}, more than all of the equity")
        object.__setattr__(self, "weights", MappingProxyType(dict(self.weights)))
        object.__setattr__(self, "notes", MappingProxyType(dict(self.notes)))


class Context:
    """Everything a strategy may know at one moment.

    No method takes a date, so a strategy has no way to ask for later data.
    """

    def __init__(
        self,
        reader: BulkReader,
        as_of: str | date | datetime,
        universe: Iterable[str],
        weights: Mapping[str, float] | None = None,
    ):
        self._reader = reader
        self._as_of = parse_as_of(as_of)
        self._universe = tuple(universe)
        self._weights = MappingProxyType(dict(weights or {}))

    @property
    def as_of(self) -> datetime:
        return self._as_of

    @property
    def universe(self) -> tuple[str, ...]:
        """The symbols that may be held."""
        return self._universe

    @property
    def weights(self) -> Mapping[str, float]:
        """What is held now, as shares of equity."""
        return self._weights

    def bars(self, symbols: Iterable[str] | None = None, lookback: int | None = None) -> pd.DataFrame:
        """Daily bars known at `as_of`, indexed by (ticker, date). Default: the whole universe.

        Use adj_* columns for signals. `lookback` keeps the newest bars of each symbol.
        Symbols outside the universe, such as a benchmark, can be read but not held.
        """
        return self._reader.read(self._universe if symbols is None else symbols, self._as_of, lookback)

    def features(self, names: Iterable[str]) -> pd.DataFrame:
        """One row per universe symbol and one column per feature. NaN where unknown."""
        return compute(names, self.bars).reindex(self._universe)


class Strategy(Protocol):
    name: str

    def decide(self, ctx: Context) -> Targets | None:
        """Target weights, or None to keep the current holdings."""
        ...


def decide(strategy: Strategy, ctx: Context) -> Targets | None:
    """Ask a strategy for its decision and refuse one it may not make."""
    targets = strategy.decide(ctx)
    if targets is None:
        return None
    if not isinstance(targets, Targets):
        raise TypeError(f"{strategy.name} returned {type(targets).__name__}, not Targets or None")
    if outside := sorted(set(targets.weights) - set(ctx.universe)):
        raise ValueError(f"{strategy.name} chose symbols outside the universe: {', '.join(outside)}")
    return targets
