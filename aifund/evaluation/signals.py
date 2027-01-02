"""Do higher scores come before higher returns? Looks at the scores, not the portfolio."""

from collections.abc import Iterable
from datetime import date

import numpy as np
import pandas as pd

from aifund.strategies import Context, ScoreStrategy
from llm_trading.bulk import BulkReader

HORIZONS = (21, 63, 126)  # trading days
GROUPS = ("lowest third", "middle third", "highest third")


def scores_and_returns(
    strategy: ScoreStrategy, universe: tuple[str, ...], days: Iterable[date], end: date, reader: BulkReader
) -> pd.DataFrame:
    """One row per (day, symbol): the score that evening and the returns that followed.

    A return starts at the next open, when an order could first fill. Nothing after
    `end` is used, so the latest rows have no long returns yet.
    """
    bars = reader.read(universe, end)
    opens = bars["adj_open"].unstack("ticker")
    closes = bars["adj_close"].unstack("ticker")
    rows = {}
    for day in days:
        row = closes.index.get_loc(pd.Timestamp(day))
        frame = {"score": strategy.scores(Context(reader, day, universe))}
        for horizon in HORIZONS:
            if row + horizon < len(closes):
                frame[horizon] = closes.iloc[row + horizon] / opens.iloc[row + 1] - 1
        rows[day] = pd.DataFrame(frame)
    table = pd.concat(rows, names=["day", "symbol"])
    return table.reindex(columns=["score", *HORIZONS]).dropna(subset="score")


def rank_correlation(table: pd.DataFrame, horizon: int) -> dict[str, float]:
    """The average over days of the correlation between score ranks and return ranks.

    Long returns overlap from one decision to the next, which leaves fewer independent
    observations, so the standard error is widened to match.
    """
    pairs = table[["score", horizon]].dropna()
    daily = pairs.groupby(level="day").apply(lambda g: g["score"].rank().corr(g[horizon].rank())).dropna()
    if len(daily) < 3:
        return {"mean": float("nan"), "error": float("nan"), "days": len(daily)}
    spacing = np.busday_count(daily.index[0], daily.index[-1]) / (len(daily) - 1)
    independent = len(daily) / max(1.0, horizon / spacing)
    return {"mean": daily.mean(), "error": daily.std() / np.sqrt(independent), "days": len(daily)}


def group_returns(table: pd.DataFrame, horizon: int = HORIZONS[0]) -> pd.Series:
    """The average later return of low, middle and high scores."""
    pairs = table[["score", horizon]].dropna()
    place = pairs.groupby(level="day")["score"].rank(method="first")
    size = pairs.groupby(level="day")["score"].transform("size")
    group = np.ceil(place / size * len(GROUPS)).astype(int) - 1
    per_day = pairs[horizon].groupby([pairs.index.get_level_values("day"), group]).mean()
    return per_day.groupby(level=1).mean().rename(index=dict(enumerate(GROUPS)))
