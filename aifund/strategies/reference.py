"""Strategies without an opinion, to compare the others with."""

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from aifund.portfolio import top_n

from .base import Context, Targets


@dataclass(frozen=True)
class FixedWeights:
    """The same weights at every decision."""

    name: str
    weights: Mapping[str, float]

    def decide(self, ctx: Context) -> Targets:
        return Targets(self.weights)


@dataclass(frozen=True)
class RandomPicks:
    """Hold `hold` symbols drawn by chance, drawn again at every decision."""

    hold: int
    seed: int

    @property
    def name(self) -> str:
        return f"random_top{self.hold}_seed{self.seed}"

    def decide(self, ctx: Context) -> Targets | None:
        known = ctx.bars(lookback=1).index.get_level_values("ticker").unique()
        if known.empty:
            return None
        rng = np.random.default_rng([self.seed, ctx.as_of.date().toordinal()])
        return Targets(top_n(pd.Series(rng.random(len(known)), index=known), self.hold))
