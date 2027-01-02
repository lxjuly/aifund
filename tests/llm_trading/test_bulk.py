import random
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from llm_trading import get_data
from llm_trading.bulk import BulkReader
from llm_trading.landing import land

SAME = ["open", "high", "low", "close", "volume", "known_at_assumed"]
ADJUSTED = ["adj_open", "adj_high", "adj_low", "adj_close", "adj_volume"]


def random_bar(rng, day):
    close = rng.uniform(20, 200)
    return dict(
        date=day.isoformat(), open=close * rng.uniform(0.98, 1.02), high=close * 1.03, low=close * 0.97,
        close=close, volume=rng.randint(100, 9999),
        divCash=rng.choice([0, 0, 0, 0, 0.5]), splitFactor=rng.choice([1, 1, 1, 1, 1, 2, 0.125]),
    )


@pytest.fixture
def landed(tmp_path):
    """Two tickers with overlapping retrievals, so bars, splits and dividends get corrected.

    GE covers a listed spin-off (2024-04-02). The dates cross a change of clocks.
    """
    rng = random.Random(7)
    days = [date(2024, 2, 20) + timedelta(d) for d in range(60)]
    days = [d for d in days if d.weekday() < 5]
    for ticker in ("GE", "AAA"):
        for run, end in enumerate((12, 20, 20, 33, len(days))):
            when = datetime(days[end - 1].year, days[end - 1].month, days[end - 1].day, tzinfo=UTC)
            bars = [random_bar(rng, d) for d in days[max(0, end - 25):end]]
            for bar in bars:
                if ticker == "GE" and bar["date"] == "2024-04-02":
                    bar["splitFactor"] = 1.253
            land(tmp_path, ticker, bars, when + timedelta(days=1, minutes=run), f"run{run}")
    return tmp_path, days


def assert_same(bulk, table):
    assert [d.date() for d in bulk.index.get_level_values("date")] == table["date"].to_pylist()
    for column in SAME:
        assert bulk[column].tolist() == table[column].to_pylist(), column
    assert [t.to_pydatetime() for t in bulk["known_at"]] == table["known_at"].to_pylist()
    for column in ADJUSTED:
        # The same product multiplied in another order can differ in the last digits.
        np.testing.assert_allclose(bulk[column], table[column].to_numpy(), rtol=1e-12, err_msg=column)


@pytest.mark.parametrize("mode", ["strict", "assumed"])
def test_matches_get_data_at_every_moment(landed, mode):
    data_dir, days = landed
    reader = BulkReader(["GE", "AAA"], mode, data_dir)
    rows = 0
    for day in [days[0] - timedelta(1), *days, days[-1] + timedelta(30)]:
        # The whole day, and each side of the 20:30 New York moment in winter and summer.
        edges = [f"{day}T20:{m}-0{h}:00" for m in ("29:59", "30:00") for h in (4, 5)]
        for as_of in [day, *(edges if day.weekday() == 0 else [])]:
            for ticker in ("GE", "AAA"):
                bulk = reader.read([ticker], as_of)
                assert_same(bulk, get_data(ticker, as_of, mode, data_dir))
                rows += len(bulk)
    assert rows > 1000


def test_lookback_keeps_the_newest_bars_with_the_same_adjustment(landed):
    data_dir, days = landed
    reader = BulkReader(["GE", "AAA"], "assumed", data_dir)
    everything, recent = reader.read(["GE", "AAA"], days[-1]), reader.read(["GE", "AAA"], days[-1], 5)
    assert len(recent) == 10
    for ticker in ("GE", "AAA"):
        assert recent.loc[ticker].equals(everything.loc[ticker].iloc[-5:])


@pytest.mark.parametrize("lookback", [None, 5])
def test_changing_a_result_does_not_change_the_next_one(landed, lookback):
    data_dir, days = landed
    reader = BulkReader(["AAA"], "assumed", data_dir)
    first = reader.read(["AAA"], days[-1], lookback)
    expected = first.copy()
    first.loc[:, "close"] = 0.0
    assert reader.read(["AAA"], days[-1], lookback).equals(expected)


def test_refuses_what_it_cannot_answer(landed):
    data_dir, days = landed
    with pytest.raises(LookupError):
        BulkReader(["ZZZ"], "assumed", data_dir)
    with pytest.raises(ValueError, match="mode"):
        BulkReader(["AAA"], "loose", data_dir)
    reader = BulkReader(["AAA"], "assumed", data_dir)
    with pytest.raises(LookupError, match="GE was not loaded"):
        reader.read(["GE"], days[-1])
    with pytest.raises(ValueError, match="time zone"):
        reader.read(["AAA"], "2024-03-01T12:00:00")
    with pytest.raises(ValueError, match="lookback"):
        reader.read(["AAA"], days[-1], 0)
