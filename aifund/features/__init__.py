"""Features: numbers per symbol, computed only from the bars they are given."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

import pandas as pd

from .price import momentum_12_1


@dataclass(frozen=True)
class Feature:
    compute: Callable[[pd.DataFrame], pd.Series]  # bars -> one value per symbol
    lookback: int  # how many bars per symbol it needs


FEATURES = {
    "momentum_12_1": Feature(momentum_12_1, lookback=253),
}


def compute(names: Iterable[str], bars: Callable[..., pd.DataFrame]) -> pd.DataFrame:
    """`bars(lookback=n)` must return the newest n bars of each symbol known at one moment."""
    names = list(names)
    if unknown := [n for n in names if n not in FEATURES]:
        raise KeyError(f"unknown features: {', '.join(unknown)}")
    return pd.DataFrame({n: FEATURES[n].compute(bars(lookback=FEATURES[n].lookback)) for n in names})


__all__ = ["FEATURES", "Feature", "compute"]
