"""Fast point-in-time reads for many tickers and many dates.

`get_data` opens the landed files for every call. A backtest asks thousands of
times, so this loads each ticker once and answers from memory. The answers must
match `get_data`; tests/llm_trading/test_bulk.py holds it to that.
"""

from collections.abc import Iterable
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from .read import NEW_YORK, Mode, parse_as_of, read_versions

_RAW = ["open", "high", "low", "close", "volume"]


class BulkReader:
    """Bars for `tickers`, loaded once. Data landed later is not picked up."""

    def __init__(self, tickers: Iterable[str], mode: Mode = "strict", data_dir: Path | None = None):
        self.mode = mode
        self._versions = {t: _load(t, mode, data_dir) for t in dict.fromkeys(tickers)}
        # Comparing strategies asks the same questions over and over. Full histories are
        # left out because they are large.
        self._recent = lru_cache(maxsize=512)(self._read)

    @property
    def retrieved_at(self) -> datetime:
        """When the newest loaded data was fetched, to identify it in a run record."""
        newest = max(v["retrieved_at"].max() for v in self._versions.values())
        return newest.astype(datetime).replace(tzinfo=UTC)

    def read(
        self, tickers: Iterable[str], as_of: str | date | datetime, lookback: int | None = None
    ) -> pd.DataFrame:
        """The bars `get_data` returns at `as_of`, indexed by (ticker, date).

        `lookback` keeps only the newest bars of each ticker. A ticker with nothing
        known yet has no rows; one that was never loaded is an error.
        """
        if lookback is not None and lookback < 1:
            raise ValueError("lookback must be at least 1")
        tickers, moment = tuple(dict.fromkeys(tickers)), parse_as_of(as_of)
        if lookback is None:
            return self._read(tickers, moment, None)
        # A copy, so that a caller who changes it does not change the next answer.
        return self._recent(tickers, moment, lookback).copy()

    def _read(self, tickers: tuple[str, ...], moment: datetime, lookback: int | None) -> pd.DataFrame:
        known_by = np.datetime64(moment.astimezone(UTC).replace(tzinfo=None), "us")
        last_day = np.datetime64(moment.astimezone(NEW_YORK).date(), "D")
        frames = {}
        for ticker in tickers:
            if ticker not in self._versions:
                raise LookupError(f"{ticker} was not loaded")
            frames[ticker] = _known(self._versions[ticker], known_by, last_day, lookback)
        if not frames:
            raise ValueError("no tickers given")
        return pd.concat(frames, names=["ticker", "date"])


def _load(ticker: str, mode: Mode, data_dir: Path | None) -> dict[str, np.ndarray]:
    table = read_versions(ticker, mode, data_dir)
    columns = {c: table[c].to_numpy() for c in [*_RAW, "divCash", "splitFactor", "is_spinoff"]}
    columns["date"] = table["date"].to_numpy().astype("datetime64[D]")
    for c in ("known_at", "retrieved_at"):
        columns[c] = table[c].to_numpy().astype("datetime64[us]")
    return columns


def _known(v: dict[str, np.ndarray], known_by, last_day, lookback: int | None) -> pd.DataFrame:
    rows = np.flatnonzero((v["known_at"] <= known_by) & (v["date"] <= last_day))
    # Versions are sorted by date, then retrieval: the last one of each date wins.
    dates = v["date"][rows]
    rows = rows[np.append(dates[1:] != dates[:-1], True)] if len(rows) else rows

    bar = {c: v[c][rows] for c in _RAW}
    split, dividend = v["splitFactor"][rows], v["divCash"][rows]
    # An action scales every bar before it, so each bar takes the product of later factors.
    # The first known bar has no prior close, and nothing before it to scale.
    price_factor = np.ones(len(rows))
    price_factor[1:] = 1 / split[1:] - dividend[1:] / bar["close"][:-1]
    share_factor = np.where(v["is_spinoff"][rows], 1.0, split)
    price_adj, volume_adj = _product_of_later(price_factor), _product_of_later(share_factor)

    frame = pd.DataFrame(
        {
            **bar,
            **{f"adj_{c}": bar[c] * price_adj for c in _RAW[:4]},
            "adj_volume": bar["volume"] * volume_adj,
            "known_at": pd.DatetimeIndex(v["known_at"][rows]).tz_localize("UTC"),
            "known_at_assumed": v["known_at"][rows] < v["retrieved_at"][rows],
        },
        index=pd.DatetimeIndex(v["date"][rows].astype("datetime64[ns]"), name="date"),
    )
    return frame if lookback is None else frame.iloc[-lookback:]


def _product_of_later(factors: np.ndarray) -> np.ndarray:
    return np.append(np.cumprod(factors[::-1])[::-1][1:], 1.0)[: len(factors)]
