"""When the New York Stock Exchange is open, from its published holiday rules.

Unplanned closures, such as a day of mourning, are not in here. After one the store has
no bar for a day this calendar expects, which looks like stale data and stops trading
until the next day's bars arrive.
"""

from datetime import date, datetime, time, timedelta
from functools import lru_cache

from pandas.tseries.holiday import (
    AbstractHolidayCalendar,
    GoodFriday,
    Holiday,
    USLaborDay,
    USMartinLutherKingJr,
    USMemorialDay,
    USPresidentsDay,
    USThanksgivingDay,
    nearest_workday,
    sunday_to_monday,
)

from llm_trading.read import NEW_YORK

OPEN = time(9, 30)
# When the store takes a day's bars as known. Half days only make this later than needed.
PUBLISHED = time(20, 30)


class _Holidays(AbstractHolidayCalendar):
    rules = [
        # On a Saturday it is not made up for: that Friday ends the year.
        Holiday("New Year", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr,
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


@lru_cache
def _holidays(year: int) -> frozenset[date]:
    return frozenset(d.date() for d in _Holidays().holidays(f"{year}-01-01", f"{year}-12-31"))


def is_session(day: date) -> bool:
    return day.weekday() < 5 and day not in _holidays(day.year)


def next_session(day: date) -> date:
    """The first trading day after `day`."""
    day += timedelta(days=1)
    while not is_session(day):
        day += timedelta(days=1)
    return day


def opening(day: date) -> datetime:
    return datetime.combine(day, OPEN, NEW_YORK)


def last_published(now: datetime) -> date:
    """The newest trading day whose bars should be in the store at `now`."""
    now = now.astimezone(NEW_YORK)
    day = now.date()
    if now.time() < PUBLISHED:
        day -= timedelta(days=1)
    while not is_session(day):
        day -= timedelta(days=1)
    return day
