"""Read-only audit of current daily bars and same-source macro cards.

Run python -m scripts.audit_index_sessions 2026-01-01 2026-12-30
The interval is inclusive. A decision timestamp clips unfinished sessions,
not the data vintage. Never reconstruct historical visibility from upsert times.
"""

import argparse
import json
import math
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text

from app.core.calendar import get_trading_dates
from app.core.us_calendar import HOLIDAYS, is_closed
from app.services.backtest_market import completed_through

UNIVERSE = {
    "cn_a": ("akshare", ("global_csi300", "global_shcomp", "global_szse")),
    "us": ("yfinance", ("global_sp500", "global_dow", "global_ndx", "global_nasdaq")),
}
BARS = """
SELECT code,trade_date,close FROM global_index_daily_bar
WHERE code IN :codes AND source=:source AND trade_date BETWEEN :start AND :end
"""
CARDS = """
SELECT code,period,value FROM macro_indicator
WHERE code IN :codes AND source=:source AND region='global' AND period BETWEEN :start AND :end
"""


def sessions(market: str, start: date, end: date, decision: datetime):
    if decision.tzinfo is None or not 0 <= (end - start).days <= 365:
        raise ValueError("Require an aware timestamp and 1-366 calendar days")
    cutoff = completed_through(market, end, decision)
    if market == "cn_a":
        expected = get_trading_dates(start, cutoff)
    elif market == "us":
        if not set(range(start.year, cutoff.year + 1)) <= {d.year for d in HOLIDAYS}:
            raise ValueError("US calendar coverage missing")
        days = (start + timedelta(days=i) for i in range((cutoff - start).days + 1))
        expected = [day for day in days if not is_closed(day)]
    else:
        raise ValueError("Unsupported calendar")
    return cutoff, set(expected)


def compare(expected, bars, cards):
    def valid(rows):
        return {
            day
            for day, value in rows.items()
            if value is not None and math.isfinite(value) and value > 0
        }

    bar_days, card_days = valid(bars), valid(cards)
    paired = expected & bar_days & card_days
    first = min(expected & card_days, default=None)
    last = max(expected & card_days, default=None)
    return {
        "first_valid_bar": min(expected & bar_days, default=None),
        "last_valid_bar": max(expected & bar_days, default=None),
        "first_valid_card": first,
        "last_valid_card": last,
        "missing_interior_cards": sorted(
            day for day in expected - cards.keys() if first and last and first < day < last
        ),
        "expected": len(expected),
        "valid_bars": len(expected & bar_days),
        "valid_cards": len(expected & card_days),
        "missing_bars": sorted(expected - bars.keys()),
        "invalid_bars": sorted((expected & bars.keys()) - bar_days),
        "missing_cards": sorted(expected - cards.keys()),
        "invalid_cards": sorted((expected & cards.keys()) - card_days),
        "unexpected_bars": sorted(bars.keys() - expected),
        "unexpected_cards": sorted(cards.keys() - expected),
        "paired": len(paired),
        "close_difference_over_001": sorted(
            day
            for day in paired
            if not math.isclose(bars[day], cards[day], rel_tol=0, abs_tol=0.01)
        ),
    }


def audit(db, start, end, decision):
    from sqlalchemy import bindparam

    output = {}
    for market, (source, codes) in UNIVERSE.items():
        cutoff, expected = sessions(market, start, end, decision)
        params = {"source": source, "start": start, "end": cutoff, "codes": codes}
        paths = []
        for sql in (BARS, CARDS):
            series = {code: {} for code in codes}
            for code, day, value in db.execute(
                text(sql).bindparams(bindparam("codes", expanding=True)), params
            ):
                if isinstance(day, str):
                    day = date.fromisoformat(day)
                series[code][day] = value
            paths.append(series)
        bars, cards = paths
        output[market] = {
            "source": source,
            "through": cutoff,
            "series": {code: compare(expected, bars[code], cards[code]) for code in codes},
        }
    return output


if __name__ == "__main__":
    from app.core.database import SessionLocal

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("--decision", type=datetime.fromisoformat, default=datetime.now(UTC))
    args = parser.parse_args()
    if args.decision.tzinfo is None or args.decision > datetime.now(UTC):
        parser.error("Provide a non-future ISO date and timezone")
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='5s'"))
        db.execute(text("SET LOCAL lock_timeout='500ms'"))
        print(json.dumps(audit(db, args.start, args.end, args.decision), default=str, indent=2))
