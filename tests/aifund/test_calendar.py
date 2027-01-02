from datetime import date, datetime

import pytest

from aifund.calendar import is_session, last_published, next_session, opening


@pytest.mark.parametrize("day", [
    "2021-01-01", "2022-01-17", "2022-02-21", "2022-04-15", "2022-05-30", "2022-06-20", "2022-07-04",
    "2022-09-05", "2022-11-24", "2022-12-26", "2023-01-02", "2021-07-05", "2020-07-03", "2024-03-29", "2024-03-30",
])
def test_closed(day):
    assert not is_session(date.fromisoformat(day))


@pytest.mark.parametrize("day", [
    "2021-12-31",  # New Year's Day 2022 was a Saturday, which moves nothing
    "2021-06-18",  # Juneteenth became an exchange holiday in 2022
    "2024-10-14", "2024-11-11", "2024-11-29", "2024-12-24",
])
def test_open(day):
    assert is_session(date.fromisoformat(day))


def test_next_session_skips_weekends_and_holidays():
    assert next_session(date(2026, 12, 31)) == date(2027, 1, 4)
    assert next_session(date(2024, 3, 28)) == date(2024, 4, 1)


def test_opening_follows_new_york_time():
    assert opening(date(2027, 1, 4)).isoformat() == "2027-01-04T09:30:00-05:00"
    assert opening(date(2027, 7, 1)).isoformat() == "2027-07-01T09:30:00-04:00"


@pytest.mark.parametrize("now, day", [
    ("2024-03-05T20:29:59-05:00", "2024-03-04"),
    ("2024-03-05T20:30:00-05:00", "2024-03-05"),
    ("2024-03-06T01:30:00+00:00", "2024-03-05"),  # the same moment, told in UTC
    ("2024-03-06T10:00:00-05:00", "2024-03-05"),
    ("2024-04-01T12:00:00-04:00", "2024-03-28"),  # Easter Monday: Friday was a holiday
])
def test_last_published(now, day):
    assert last_published(datetime.fromisoformat(now)).isoformat() == day
