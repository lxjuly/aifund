"""Strategies that score every symbol and hold the best ones."""

from dataclasses import dataclass

import pandas as pd

from aifund.portfolio import top_n

from .base import Context, Targets


@dataclass(frozen=True)
class ScoreStrategy:
    """Hold the `hold` symbols with the highest value of one feature, equally weighted."""

    name: str
    feature: str
    hold: int

    def scores(self, ctx: Context) -> pd.Series:
        """One score per symbol, higher is better. NaN where there is not enough history."""
        return ctx.features([self.feature])[self.feature]

    def decide(self, ctx: Context) -> Targets | None:
        scores = self.scores(ctx).dropna()
        if scores.empty:
            return None  # Nothing can be ranked yet, which is no reason to sell.
        weights = top_n(scores, self.hold)
        return Targets(weights, {s: f"{self.feature} {scores[s]:+.4f}" for s in weights})
