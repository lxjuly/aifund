from datetime import UTC, date, datetime

import pytest

from llm_trading import get_actions, get_data
from llm_trading.landing import land


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def bar(day, close, div=0.0, split=1.0, volume=100):
    return dict(date=f"{day}T00:00:00.000Z", open=close, high=close, low=close, close=close,
                volume=volume, divCash=div, splitFactor=split)


@pytest.fixture
def put(tmp_path):
    def put(when, *bars, run_id="r"):
        return land(tmp_path, "AAA", list(bars), at(when), run_id)
    return put


@pytest.fixture
def read(tmp_path):
    def read(as_of, mode="strict"):
        return get_data("AAA", as_of, mode, tmp_path).to_pylist()
    return read


def closes(rows, column="close"):
    return [r[column] for r in rows]


def test_strict_hides_backfill_and_assumed_flags_it(put, read):
    put("2024-06-20T02:00", bar("2024-06-03", 10), bar("2024-06-04", 11))
    assert read("2024-06-04") == []
    rows = read("2024-06-03", "assumed")
    assert closes(rows) == [10]
    assert rows[0]["known_at_assumed"] and rows[0]["known_at"] == at("2024-06-04T00:30")
    # Once really retrieved, strict sees it too.
    assert closes(read("2024-06-20")) == [10, 11]


@pytest.mark.parametrize("mode", ["strict", "assumed"])
def test_later_landings_never_change_an_earlier_answer(put, read, mode):
    put("2024-06-04T01:00", bar("2024-06-03", 100))
    put("2024-06-05T01:00", bar("2024-06-03", 100), bar("2024-06-04", 100))
    before = {d: read(d, mode) for d in ("2024-06-03", "2024-06-04")}
    # A price correction, a split and a dividend all arrive later.
    put("2024-06-07T01:00", bar("2024-06-03", 90), bar("2024-06-04", 100),
        bar("2024-06-05", 25, split=4), bar("2024-06-06", 24, div=1))
    assert {d: read(d, mode) for d in before} == before
    assert closes(read("2024-06-06", mode)) == [90, 100, 25, 24]


def test_assumed_mode_does_not_backdate_corrections(put, read):
    put("2024-06-10T01:00", bar("2024-06-03", 100))
    put("2024-06-12T01:00", bar("2024-06-03", 90))
    assert closes(read("2024-06-10", "assumed")) == [100]
    assert closes(read("2024-06-11", "assumed")) == [90]


def test_split_and_dividend_adjustment_starts_on_the_ex_date(put, read):
    put("2024-07-01T00:00", bar("2024-06-03", 100), bar("2024-06-04", 25, split=4, volume=400),
        bar("2024-06-05", 24, div=1))
    assert closes(read("2024-06-03", "assumed"), "adj_close") == [100]
    split = read("2024-06-04", "assumed")
    assert closes(split, "adj_close") == pytest.approx([25, 25])
    assert closes(split, "adj_volume") == pytest.approx([400, 400])
    both = read("2024-06-05", "assumed")
    assert closes(both, "adj_close") == pytest.approx([24, 24, 24])
    assert closes(both) == [100, 25, 24]


def test_split_and_dividend_on_the_same_day(put, read):
    # 100 before = 25 per new share; less a 1.00 dividend = 24.
    put("2024-07-01T00:00", bar("2024-06-03", 100), bar("2024-06-04", 24, div=1, split=4))
    assert closes(read("2024-07-01"), "adj_close") == pytest.approx([24, 24])


def test_cancelled_action_disappears_only_after_the_correction(put, tmp_path):
    put("2024-06-05T01:00", bar("2024-06-03", 100), bar("2024-06-04", 99, div=1))
    put("2024-06-07T01:00", bar("2024-06-04", 99))
    actions = lambda d: get_actions("AAA", d, data_dir=tmp_path).to_pylist()
    assert [(a["ex_date"], a["action_type"], a["value"]) for a in actions("2024-06-05")] == [
        (date(2024, 6, 4), "dividend", 1.0)
    ]
    assert actions("2024-06-06") == []


def test_as_of_date_ends_at_midnight_in_new_york(put, read):
    put("2024-06-04T03:59", bar("2024-06-03", 10))
    put("2024-06-04T04:00", bar("2024-06-03", 11), run_id="next-day")
    assert closes(read("2024-06-03")) == [10]
    assert closes(read("2024-06-04")) == [11]
    # Winter: New York midnight is 05:00 UTC.
    put("2024-12-04T04:59", bar("2024-12-03", 12))
    assert closes(read("2024-12-03"))[-1] == 12


def test_exact_times_are_honoured_and_naive_times_refused(put, read):
    put("2024-06-04T01:00", bar("2024-06-03", 10))
    assert read("2024-06-04T00:59:59+00:00") == []
    assert closes(read("2024-06-04T01:00:00+00:00")) == [10]
    with pytest.raises(ValueError, match="time zone"):
        read("2024-06-04T01:00:00")


def test_unknown_ticker_and_mode_are_errors(put, read, tmp_path):
    put("2024-06-04T01:00", bar("2024-06-03", 10))
    with pytest.raises(LookupError):
        get_data("ZZZ", "2024-06-03", data_dir=tmp_path)
    with pytest.raises(ValueError):
        read("2024-06-03", "loose")
