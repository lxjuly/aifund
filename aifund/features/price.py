"""Features from daily prices. Input: bars indexed by (ticker, date)."""

import pandas as pd

MONTH = 21  # trading days
YEAR = 252


def momentum_12_1(bars: pd.DataFrame) -> pd.Series:
    """The adjusted return from 12 months ago to 1 month ago.

    The latest month is skipped because it tends to reverse. All symbols are
    compared over the same dates; one without a bar on either date gets NaN.
    """
    closes = bars["adj_close"].unstack("ticker").sort_index()
    if len(closes) <= YEAR:
        return pd.Series(float("nan"), index=closes.columns)
    return closes.iloc[-1 - MONTH] / closes.iloc[-1 - YEAR] - 1
