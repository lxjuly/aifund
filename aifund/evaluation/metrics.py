"""Numbers that describe one equity curve, or compare two."""

import numpy as np
import pandas as pd

from aifund.backtest import Result

DAYS = 252  # trading days in a year
BLOCK = 21  # days kept together when resampling, because volatile days come in runs
RESAMPLES = 2000


def performance(equity: pd.Series) -> dict[str, float]:
    """`equity` is indexed by date. Cash is taken to earn nothing, so Sharpe uses a zero rate."""
    returns = equity.pct_change().dropna()
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    downside = np.sqrt(np.mean(np.minimum(returns, 0) ** 2))
    return {
        "annual_return": (equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1,
        "volatility": returns.std() * np.sqrt(DAYS),
        "sharpe": sharpe(returns),
        "sortino": returns.mean() / downside * np.sqrt(DAYS) if downside > 0 else float("nan"),
        "max_drawdown": (equity / equity.cummax() - 1).min(),
    }


def sharpe(returns: pd.Series) -> float:
    return returns.mean() / returns.std() * np.sqrt(DAYS) if returns.std() > 0 else float("nan")


def trading(result: Result) -> dict[str, float]:
    """What it took to get there. Turnover of 1 means replacing the whole portfolio once a year."""
    equity = result.equity["equity"]
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    traded = sum(f.qty * f.price for f in result.fills)
    return {
        "turnover": traded / 2 / equity.mean() / years,
        "costs": result.costs,
        "invested": (result.equity["holdings"] / equity).mean(),
    }


def yearly_returns(equity: pd.Series) -> pd.Series:
    """One return per calendar year. The first and last year may be incomplete."""
    ends = equity.groupby([d.year for d in equity.index]).last()
    starts = ends.shift().fillna(equity.iloc[0])
    return ends / starts - 1


def sharpe_ranges(equity: pd.Series, other: pd.Series, seed: int = 0) -> dict[str, tuple[float, float]]:
    """95% ranges for the Sharpe ratio, and for how far it is above the other curve's.

    Redraws the history in blocks of days. Both curves get the same days, so a market
    move that hit both cancels out in the difference.
    """
    returns = pd.DataFrame({"a": equity, "b": other}).pct_change().dropna().to_numpy()
    n = len(returns)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n, size=(RESAMPLES, -(-n // BLOCK)))
    days = ((starts[:, :, None] + np.arange(BLOCK)) % n).reshape(RESAMPLES, -1)[:, :n]
    drawn = returns[days]
    with np.errstate(divide="ignore", invalid="ignore"):
        ratios = drawn.mean(axis=1) / drawn.std(axis=1, ddof=1) * np.sqrt(DAYS)
    return {
        "sharpe": tuple(np.percentile(ratios[:, 0], [2.5, 97.5])),
        "difference": tuple(np.percentile(ratios[:, 0] - ratios[:, 1], [2.5, 97.5])),
    }
