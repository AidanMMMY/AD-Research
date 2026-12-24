from datetime import date, datetime

import pytest

from app.core import calendar
from app.core.scheduler import _latest_a_share_close


def test_year_rollover():
    last, first = date(2026, 12, 31), date(2027, 1, 4)
    assert calendar.next_trading_day(last) == first
    assert calendar.previous_trading_day(first) == last
    assert calendar.get_trading_dates(last, first) == [last, first]
    assert _latest_a_share_close(datetime(2027, 1, 4, 14, 59)) == last
    assert _latest_a_share_close(datetime(2027, 1, 4, 15)) == first
    assert len(calendar.get_trading_dates(date(2027, 1, 1), date(2027, 12, 31))) == 243


@pytest.mark.parametrize("month,start,end", [(1,1,4),(2,5,15),(4,3,6),(5,1,6),(6,9,10),(9,15,16),(10,1,8)])
def test_reopening(month, start, end):
    first = date(2027, month, end)
    assert calendar.get_trading_dates(date(2027, month, start), first) == [first]
    assert not calendar.is_trading_day(date(2027, 5, 8))


def test_expired_or_missing_calendar(monkeypatch):
    assert calendar.calendar_health(date(2027, 12, 1))["status"] == "warn"
    with pytest.raises(calendar.CalendarCoverageError):
        calendar.last_n_trading_days(1, date(2028, 1, 3))
    monkeypatch.setattr(calendar, "_TRADING_DATES", ())
    with pytest.raises(calendar.CalendarCoverageError):
        calendar.is_trading_day(date(2027, 1, 4))
