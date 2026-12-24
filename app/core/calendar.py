"""A-share calendar. Never treat missing coverage as a market holiday."""

import json
import logging
from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import akshare as ak

# 深证会〔2026〕492号, 2026-12-23. Includes all seven exchange holiday windows.
# https://m.10jqka.com.cn/20261223/c683195786.shtml
# https://www.stcn.com/article/detail/4393333.html
_CLOSED_2027 = ((101, 103), (205, 213), (403, 405), (501, 505), (609, 609), (915, 915), (1001, 1007))
_THROUGH = date(2027, 12, 31)


class CalendarCoverageError(ValueError):
    """Requested date is outside the verified trading schedule."""


def _today() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def _load_trading_dates() -> tuple[date, ...]:
    path = Path(ak.__file__).parent / "file_fold" / "calendar.json"
    try:
        dates = {date.fromisoformat(str(d)) for d in json.loads(path.read_text("utf-8"))}
    except (OSError, TypeError, ValueError):
        logging.getLogger(__name__).exception("Cannot load historical A-share calendar")
        return ()
    if date(2026, 12, 31) not in dates:
        logging.getLogger(__name__).error("Historical A-share calendar incomplete")
        return ()
    dates = {d for d in dates if d.year <= 2026}
    day = date(2027, 1, 1)
    while day <= _THROUGH:
        md = day.month * 100 + day.day
        if day.weekday() < 5 and not any(start <= md <= end for start, end in _CLOSED_2027):
            dates.add(day)
        day += timedelta(days=1)
    return tuple(sorted(dates))


_TRADING_DATES = _load_trading_dates()


def calendar_health(today: date | None = None) -> dict:
    if not _TRADING_DATES:
        return {"status": "warn", "detail": "calendar_missing"}
    remaining = (_THROUGH - (today or _today())).days
    return {
        "status": "ok" if remaining > 45 else "warn",
        "through": _THROUGH.isoformat(),
        "days_remaining": remaining,
        "source": "AKShare + SZSE 2026-492",
    }


def _check(d: date) -> None:
    if not _TRADING_DATES or not _TRADING_DATES[0] <= d <= _THROUGH:
        raise CalendarCoverageError(f"A-share trading calendar unavailable for {d}")


def is_trading_day(d: date) -> bool:
    _check(d)
    i = bisect_left(_TRADING_DATES, d)
    return i < len(_TRADING_DATES) and _TRADING_DATES[i] == d


def get_trading_dates(start: date, end: date) -> list[date]:
    """Sorted sessions in the inclusive interval."""
    if start > end:
        return []
    _check(start)
    _check(end)
    return list(_TRADING_DATES[bisect_left(_TRADING_DATES, start):bisect_right(_TRADING_DATES, end)])


def last_n_trading_days(n: int, anchor: date | None = None) -> list[date]:
    if n <= 0:
        return []
    anchor = anchor or _today()
    _check(anchor)
    end = bisect_right(_TRADING_DATES, anchor)
    return list(_TRADING_DATES[max(0, end - n):end])


def next_trading_day(anchor: date | None = None) -> date | None:
    anchor = anchor or _today()
    _check(anchor)
    i = bisect_right(_TRADING_DATES, anchor)
    return _TRADING_DATES[i] if i < len(_TRADING_DATES) else None


def previous_trading_day(anchor: date | None = None) -> date | None:
    anchor = anchor or _today()
    _check(anchor)
    i = bisect_left(_TRADING_DATES, anchor)
    return _TRADING_DATES[i - 1] if i else None
