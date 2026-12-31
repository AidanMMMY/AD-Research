"""Validate one instrument's archived Tushare daily_basic against raw daily bars.

The archive runner verifies listing identity, listing dates, the trading calendar
and API pagination before this stage. Only observed same-day values are eligible.
"""

import re
from collections.abc import Mapping
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Integer digits before the decimal point in StockFundamental's NUMERIC(*,4).
# Share counts are in 万股, market values in 万元, turnover in percent.
_INTEGER_DIGITS = {
    "pe": 10,
    "pe_ttm": 8,
    "pb": 8,
    "total_mv": 14,
    "circ_mv": 14,
    "turnover_rate": 10,
    "turnover_rate_f": 4,
    "volume_ratio": 4,
    "total_share": 14,
    "float_share": 14,
    "free_share": 14,
}
FUND_FIELDS = tuple(_INTEGER_DIGITS)
# Retain unmapped metrics in the source archive only.
_ARCHIVE_ONLY = ("ps_ttm", "dv_ttm")
_QUANTUM = Decimal("0.0001")


def _number(value: object, field: str, day: date) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"invalid {field} on {day}") from exc
    if not number.is_finite():
        raise ValueError(f"nonfinite {field} on {day}")
    if field in ("vol", "turnover_rate", "turnover_rate_f", "volume_ratio") and number < 0:
        raise ValueError(f"negative {field} on {day}")
    if field in _INTEGER_DIGITS:
        try:
            number = number.quantize(_QUANTUM, rounding=ROUND_HALF_UP)
        except InvalidOperation as exc:
            raise ValueError(f"out of range {field} on {day}") from exc
        if number.adjusted() >= _INTEGER_DIGITS[field]:
            raise ValueError(f"out of range {field} on {day}")
    if (field == "close" or field.endswith(("_share", "_mv"))) and number <= 0:
        raise ValueError(f"nonpositive {field} on {day}")
    return number


def _by_date(api: str, code: str, start: date, end: date, records: list[dict]) -> dict[date, dict]:
    by_date = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError(f"{api} invalid record")
        if record.get("ts_code") != code:
            raise ValueError(f"{api} identity mismatch for {code}")
        raw_date = record.get("trade_date")
        if not isinstance(raw_date, str) or not re.fullmatch(r"[0-9]{8}", raw_date):
            raise ValueError(f"{api} invalid trade_date")
        day = date.fromisoformat(raw_date)
        if not start <= day <= end:
            raise ValueError(f"{api} trade_date outside slice: {day}")
        if day in by_date and by_date[day] != record:
            raise ValueError(f"{api} conflicting duplicate on {day}")
        by_date[day] = record
    return by_date


def validate_fund(
    code: str, start: date, end: date, snapshots: dict[str, list[dict]]
) -> tuple[list[dict], dict]:
    """Return rows for StockFundamental and a JSON-safe slice receipt.

    A missing API response is an error; an explicitly empty response is not.
    Gap dates are relative to trades, never calendar days. Unsupported means
    absent from this response's fields, not a judgement about API entitlement.
    """
    if not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", code) or start > end:
        raise ValueError("invalid stock code or archive slice")
    for api in ("daily", "daily_basic"):
        if not isinstance(snapshots.get(api), list):
            raise ValueError(f"missing {api} snapshot")
    daily = _by_date("daily", code, start, end, snapshots["daily"])
    basic = _by_date("daily_basic", code, start, end, snapshots["daily_basic"])
    trades = {
        day for day, bar in daily.items() if "vol" not in bar or _number(bar["vol"], "vol", day) > 0
    }
    fields = FUND_FIELDS + _ARCHIVE_ONLY
    present = {key for item in basic.values() for key in item}
    earliest = dict.fromkeys(fields)
    nonnull = dict.fromkeys(fields, 0)
    rows = []
    empty_dates = []
    for day in sorted(trades & basic.keys()):
        item = basic[day]
        if _number(item.get("close"), "close", day) != _number(
            daily[day].get("close"), "close", day
        ):
            raise ValueError(f"daily_basic raw close mismatch on {day}")
        values = {}
        for field in fields:
            raw = item.get(field)
            value = None if raw is None else _number(raw, field, day)
            if value is not None:
                nonnull[field] += 1
                if earliest[field] is None:
                    earliest[field] = day.isoformat()
            if field in _INTEGER_DIGITS:
                values[field] = value
        if all(value is None for value in values.values()):
            empty_dates.append(day.isoformat())
            continue
        rows.append({"stock_code": code, "trade_date": day, **values})

    missing = trades - {row["trade_date"] for row in rows}
    return rows, {
        "rows": len(rows),
        "daily_rows": len(daily),
        "daily_basic_rows": len(basic),
        "trade_days": len(trades),
        "duplicates": {
            "daily": len(snapshots["daily"]) - len(daily),
            "daily_basic": len(snapshots["daily_basic"]) - len(basic),
        },
        "earliest": earliest,
        "nonnull": nonnull,
        "unsupported": sorted(set(fields) - present) if basic else [],
        "archive_only": list(_ARCHIVE_ONLY),
        "gaps": len(missing),
        "gap_dates": [day.isoformat() for day in sorted(missing)],
        "no_trade_dates": [day.isoformat() for day in sorted(basic.keys() - trades)],
        "empty_dates": empty_dates,
    }


def fund_patch(existing: Mapping, incoming: Mapping) -> tuple[dict, list[str]]:
    """Plan only null fills and report conflicting fields; recheck nulls at write time."""
    if any(existing[key] != incoming[key] for key in ("stock_code", "trade_date")):
        raise ValueError("stock_fundamental identity mismatch")
    updates, conflicts = {}, []
    for field in FUND_FIELDS:
        current, proposed = existing[field], incoming[field]
        if proposed is None:
            continue
        if current is None:
            updates[field] = proposed
        elif Decimal(str(current)) != proposed:
            conflicts.append(field)
    return updates, conflicts
