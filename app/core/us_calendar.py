"""Full closures of the regular US equity session. Early closes are trading days.

NYSE 2026–28 schedule, checked 2026-12-26
https://www.nyse.com/trade/hours-calendars
Outside published coverage we keep weekday data and never infer a holiday from
an empty response or a zero-volume bar.
"""

from datetime import date

from sqlalchemy import and_, extract, or_, select

_CLOSURES = {
    2026: "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
    2027: "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
    2028: "01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25",
}
HOLIDAYS = frozenset(
    date.fromisoformat(f"{year}-{day}") for year, days in _CLOSURES.items() for day in days.split()
)


def is_closed(day: date) -> bool:
    return day.weekday() >= 5 or day in HOLIDAYS


def session_rows(frame):
    """Filter only US pipeline data, retaining provider quality metadata."""
    if frame.empty:
        return frame
    import pandas as pd

    days = pd.to_datetime(frame["trade_date"], errors="coerce").dt.date
    return frame.loc[days.map(lambda day: pd.notna(day) and not is_closed(day))].copy()


def session_date(day):
    return and_(day.not_in(HOLIDAYS), extract("dow", day).between(1, 5))


def valid_bar(bar):
    """Apply before LIMIT, rank, or max. Unclassified and non-US instruments pass through."""
    from app.models.etf import ETFInfo

    us = select(ETFInfo.code).where(ETFInfo.market == "US").correlate(None)
    return or_(
        session_date(bar.trade_date),
        bar.etf_code.not_in(us),
    )
