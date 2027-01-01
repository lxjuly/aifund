from datetime import UTC, date, datetime

import httpx
import pytest

from llm_trading.fetch import fetch_ticker, make_client, start_date
from llm_trading.landing import land, landed_files
from llm_trading.read import get_data

NOW = datetime(2024, 6, 4, 1, tzinfo=UTC)
BAR = {
    "date": "2024-06-03T00:00:00.000Z", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 10,
    "adjOpen": 1, "adjHigh": 2, "adjLow": 1, "adjClose": 2, "adjVolume": 10,
    "divCash": 0.0, "splitFactor": 1.0,
}


def test_landing_only_adds_files(tmp_path):
    first = land(tmp_path, "AAA", [BAR], NOW, "one")
    content = first.read_bytes()
    with pytest.raises(FileExistsError):
        land(tmp_path, "AAA", [{**BAR, "close": 9}], NOW, "one")
    land(tmp_path, "AAA", [{**BAR, "close": 9}], NOW, "two")
    assert first.read_bytes() == content
    assert len(landed_files(tmp_path, "AAA")) == 2
    assert not list(first.parent.glob(".*.tmp"))


@pytest.mark.parametrize("bars", [
    [], [BAR, BAR], [{**BAR, "close": None}], [{**BAR, "splitFactor": 0}],
])
def test_bad_responses_land_nothing(tmp_path, bars):
    with pytest.raises(ValueError):
        land(tmp_path, "AAA", bars, NOW, "one")
    assert landed_files(tmp_path, "AAA") == []


def test_ticker_cannot_escape_the_data_dir(tmp_path):
    with pytest.raises(ValueError):
        land(tmp_path, "../X", [BAR], NOW, "one")


def test_start_date_covers_missed_runs(tmp_path):
    begin = date(2015, 1, 1)
    assert start_date(tmp_path, "AAA", begin) == begin
    land(tmp_path, "AAA", [BAR], NOW, "one")
    assert start_date(tmp_path, "AAA", begin) == date(2024, 5, 4)
    assert start_date(tmp_path, "AAA", begin, full=True) == begin


def test_fetch_lands_what_the_vendor_sent(tmp_path):
    def vendor(request):
        assert request.url.path == "/tiingo/daily/AAA/prices"
        assert request.url.params["startDate"] == "2024-06-01"
        assert request.headers["Authorization"] == "Token secret"
        assert "secret" not in str(request.url)
        return httpx.Response(200, json=[BAR])

    before = datetime.now(UTC)
    with make_client("secret", httpx.MockTransport(vendor)) as client:
        fetch_ticker(client, tmp_path, "AAA", date(2024, 6, 1), "run")
    (row,) = get_data("AAA", datetime.now(UTC), data_dir=tmp_path).to_pylist()
    assert row["close"] == 2 and before <= row["retrieved_at"] <= datetime.now(UTC)


def test_http_error_lands_nothing(tmp_path):
    transport = httpx.MockTransport(lambda request: httpx.Response(429))
    with make_client("secret", transport) as client, pytest.raises(httpx.HTTPStatusError):
        fetch_ticker(client, tmp_path, "AAA", date(2024, 6, 1), "run")
    assert landed_files(tmp_path, "AAA") == []
