"""Turn scores into weights."""

import pandas as pd


def top_n(scores: pd.Series, n: int) -> dict[str, float]:
    """The n highest scores, 1/n each. Ties go to the alphabetically first symbol.

    With fewer than n scores the rest stays in cash, rather than making each position larger.
    """
    if n < 1:
        raise ValueError("n must be at least 1")
    ranked = sorted(scores.dropna().items(), key=lambda item: (-item[1], item[0]))
    return {symbol: 1 / n for symbol, _ in ranked[:n]}
