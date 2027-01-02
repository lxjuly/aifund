from datetime import UTC, date, datetime

import pytest

from llm_trading import get_actions, get_data
from llm_trading.checks import check_data
from llm_trading.landing import land


def bar(day, close, adj=None, div=0.0, split=1.0, volume=100, **other):
    return dict(date=day, open=close, high=close, low=close, close=close, volume=volume,
                adjClose=close if adj is None else adj, divCash=div, splitFactor=split) | other


@pytest.fixture
def put(tmp_path):
    def put(ticker, *bars, when="2026-01-01T00:00"):
        land(tmp_path, ticker, list(bars), datetime.fromisoformat(when).replace(tzinfo=UTC), "r")
    return put


@pytest.fixture
def check(tmp_path):
    return lambda *tickers: check_data(list(tickers), tmp_path)


def test_spinoff_coded_as_a_split_changes_prices_but_not_volume(put, tmp_path):
    put("GE", bar("2024-04-01", 125), bar("2024-04-02", 100, split=1.25))
    rows = get_data("GE", "2026-01-02", data_dir=tmp_path).to_pylist()
    assert [r["adj_close"] for r in rows] == pytest.approx([100, 100])
    assert [r["adj_volume"] for r in rows] == [100, 100]
    [action] = get_actions("GE", "2026-01-02", data_dir=tmp_path).to_pylist()
    assert (action["ex_date"], action["action_type"]) == (date(2024, 4, 2), "spinoff")
    assert action["value"] == pytest.approx(25)


def test_spinoff_coded_as_a_dividend_is_not_a_dividend(put, tmp_path):
    put("GE", bar("2019-02-25", 10), bar("2019-02-26", 9, div=0.5))
    [action] = get_actions("GE", "2026-01-02", data_dir=tmp_path).to_pylist()
    assert action["action_type"] == "spinoff"
    assert action["value"] == pytest.approx(0.5)


def test_spinoff_dates_apply_only_to_their_ticker(put, tmp_path):
    put("AAA", bar("2024-04-01", 125), bar("2024-04-02", 100, split=1.25))
    [action] = get_actions("AAA", "2026-01-02", data_dir=tmp_path).to_pylist()
    assert action["action_type"] == "split"


def test_good_data_has_no_problems(put, check):
    put("AAA", bar("2024-06-03", 100, adj=24), bar("2024-06-04", 25, adj=24, split=4),
        bar("2024-06-05", 24, div=1))
    put("BBB", bar("2024-06-04", 10), bar("2024-06-05", 10))  # listed a day later
    assert check("AAA", "BBB") == {"AAA": [], "BBB": []}


def test_vendor_rebasing_between_retrievals_is_not_a_problem(put, check):
    put("AAA", bar("2024-06-03", 100), bar("2024-06-04", 100), when="2024-06-05T01:00")
    put("AAA", bar("2024-06-04", 100, adj=50), bar("2024-06-05", 50, div=50), when="2024-06-06T01:00")
    assert check("AAA") == {"AAA": []}


@pytest.mark.parametrize("bars, message", [
    ([bar("2024-06-07", 10), bar("2024-06-08", 10)], "weekend"),
    ([bar("2024-06-03", 10), bar("2024-06-10", 10)], "gap of 7 days"),
    ([bar("2024-06-03", 10, high=9)], "outside the low-high range"),
    ([bar("2024-06-03", 10, volume=0)], "no volume"),
    ([bar("2024-06-03", 125, adj=99.76), bar("2024-06-04", 100, split=1.253)], "looks like a spin-off"),
    ([bar("2024-06-03", 100, adj=90), bar("2024-06-04", 90)], "away from Tiingo's"),
    ([bar("2024-06-03", 10) | {"adjClose": None}], "no vendor adjusted close"),
])
def test_each_problem_is_reported(put, check, bars, message):
    put("AAA", *bars)
    [problem] = check("AAA")["AAA"]
    assert message in problem


def test_missing_bars_and_missing_known_actions_are_reported(put, check):
    put("AAA", bar("2024-04-01", 10), bar("2024-04-02", 10), bar("2024-04-03", 10))
    put("GE", bar("2024-04-01", 10), bar("2024-04-03", 10))
    put("NVDA", bar("2024-06-07", 10), bar("2024-06-10", 10))
    found = check("AAA", "GE", "NVDA", "ZZZ")
    assert any("2024-04-02: no bar" in p for p in found["GE"])
    assert any("GE Vernova spin-off is missing" in p for p in found["GE"])
    assert any("expected a split of 10" in p for p in found["NVDA"])
    assert "nothing has been fetched" in found["ZZZ"][0]
