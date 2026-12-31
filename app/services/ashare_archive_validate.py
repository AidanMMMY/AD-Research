"""Validate one listing-bounded, inclusive Tushare A-share archive slice, without I/O.

The caller owns instrument identity/listing checks, response pagination, and
continuity with bars *outside* this slice. This module never invents a bar,
normalizes a cumulative factor, or derives a new reference close.
"""

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_EXCHANGES = {"SH": "SSE", "SZ": "SZSE", "BJ": "BSE"}


class ArchiveValidationError(ValueError):
    """Stable short reason plus JSON-safe context, never the provider payload."""

    def __init__(self, reason: str, **diagnostics):
        super().__init__(reason)
        self.diagnostics = diagnostics


def _day(row: dict, field: str, start: date, end: date) -> date:
    value = row.get(field)
    if not isinstance(value, str) or not re.fullmatch("[0-9]{8}", value):
        raise ArchiveValidationError("invalid_date")
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise ArchiveValidationError("invalid_date") from None
    if not start <= day <= end:
        raise ArchiveValidationError("outside_window")
    return day


def _number(row: dict, field: str, precision: int, scale: int) -> Decimal:
    """Require exact representability in the bar/history columns."""
    try:
        number = Decimal(str(row.get(field)))
    except InvalidOperation:
        raise ArchiveValidationError("invalid_number", field=field) from None
    if (
        not number.is_finite()
        or (number <= 0 and field != "pct_chg")
        or number.copy_abs() >= 10 ** (precision - scale)
        or number != number.quantize(Decimal(1).scaleb(-scale))
    ):
        raise ArchiveValidationError("invalid_number", field=field)
    return number


def _calendar(rows: list[dict], exchange: str, start: date, end: date) -> set[date]:
    days = {}
    for row in rows:
        day = _day(row, "cal_date", start, end)
        if row.get("exchange") != exchange:
            raise ArchiveValidationError("calendar_exchange")
        if day in days or str(row.get("is_open")) not in ("0", "1"):
            raise ArchiveValidationError("invalid_calendar")
        days[day] = str(row["is_open"]) == "1"
    if len(days) != (end - start).days + 1:
        raise ArchiveValidationError("incomplete_calendar")
    return {day for day, opened in days.items() if opened}


def _bar(code: str, day: date, row: dict, factor: Decimal, diagnostics: dict) -> dict:
    prices = {k: _number(row, k, 12, 4) for k in ("open", "high", "low", "close", "pre_close")}
    if not all(prices["low"] <= prices[x] <= prices["high"] for x in ("open", "close")):
        raise ArchiveValidationError("invalid_ohlc", day=str(day))
    change = _number(row, "pct_chg", 8, 4)
    # Older quotes may round first to four and then to two percentage decimals.
    calculated = (prices["close"] - prices["pre_close"]) * 100 / prices["pre_close"]
    if abs(calculated - change) > Decimal("0.0051"):
        raise ArchiveValidationError("pct_mismatch", day=str(day))
    # Positive lots, including hundredths for odd shares. Match update_daily_data.py
    # (truncate to whole lots for BIGINT). Keep fractional lots in the source snapshot.
    lots = _number(row, "vol", 21, 2)
    volume = int(lots)
    if not 0 < volume < 2**63:
        raise ArchiveValidationError("invalid_volume", day=str(day))
    diagnostics["fractional_volume"] += int(volume != lots)
    # Tushare quotes amounts in thousands of yuan, down to one fen.
    # Preserve the snapshot and match PostgreSQL NUMERIC(18,4) on the bar.
    exact_amount = _number(row, "amount", 19, 5)
    amount = exact_amount.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    if not 0 < amount < 10**14:
        raise ArchiveValidationError("invalid_number", field="amount")
    diagnostics["rounded_amount_days"] += int(amount != exact_amount)
    return {
        "etf_code": code,
        "trade_date": day,
        **prices,
        "change_pct": change,
        "volume": volume,
        "amount": amount,
        "adj_factor": factor,
        "is_synthetic": False,
    }


def _check_join(previous: dict, bar: dict, after_halt: bool, diagnostics: dict) -> None:
    # The ex-rights reference, not the current close, should offset a change
    # in the cumulative factor. Allow a one-cent tick and legacy factor rounding.
    ratio = bar["adj_factor"] / previous["adj_factor"]
    reference = previous["close"] / ratio
    if abs(bar["pre_close"] - reference) <= max(Decimal("0.01"), reference / 1000):
        return
    day = str(bar["trade_date"])
    # A long halt may encompass a corporate action with an unchanged quoted
    # reference on resumption. Flag it, never use this exception for a basis cliff.
    if (
        after_halt
        and previous["close"] == bar["pre_close"]
        and Decimal("0.5") <= ratio <= 2
        and Decimal("0.5") <= bar["close"] / reference <= 2
    ):
        diagnostics["factor_gaps_after_halt"].append(day)
        return
    raise ArchiveValidationError("factor_discontinuity", day=day)


def validate_prices(
    code: str, start: date, end: date, snapshots: dict[str, list[dict]]
) -> tuple[list[dict], dict]:
    """Return ascending paired bars and counts, or reject the entire slice."""
    if not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", code) or start > end:
        raise ArchiveValidationError("invalid_scope")
    for api in ("trade_cal", "daily", "adj_factor", "suspend_d"):
        if not isinstance(snapshots.get(api), list) or not all(
            isinstance(row, dict) for row in snapshots[api]
        ):
            raise ArchiveValidationError("invalid_snapshot", api=api)

    opened = _calendar(snapshots["trade_cal"], _EXCHANGES[code[-2:]], start, end)
    quotes, factors = {}, {}
    halted, resumed = set(), set()
    for api in ("daily", "adj_factor", "suspend_d"):
        for row in snapshots[api]:
            if row.get("ts_code") != code:
                raise ArchiveValidationError("code_mismatch", api=api)
            day = _day(row, "trade_date", start, end)
            if day not in opened:
                raise ArchiveValidationError("closed_day", api=api, day=str(day))
            if api == "suspend_d":
                if "suspend_timing" not in row or row.get("suspend_type") not in ("S", "R"):
                    raise ArchiveValidationError("invalid_suspension", day=str(day))
                if row["suspend_type"] == "R":
                    resumed.add(day)
                elif row["suspend_timing"] is None or row["suspend_timing"] == "":
                    halted.add(day)
            elif api == "daily":
                if day in quotes:
                    raise ArchiveValidationError("duplicate_quote", day=str(day))
                quotes[day] = row
            else:
                if day in factors:
                    raise ArchiveValidationError("duplicate_factor", day=str(day))
                factors[day] = _number(row, "adj_factor", 18, 8)

    # Historical S rows with no timing can overlap genuine trades. A full
    # suspension is only inferred when no quote or same-day resumption exists.
    suspended = halted - quotes.keys() - resumed
    diagnostics = {
        "open_days": len(opened),
        "quoted_days": len(quotes),
        "suspended_days": len(suspended),
        "suspension_with_quotes": len(halted & quotes.keys()),
        "missing_open_days": sorted(map(str, opened - quotes.keys() - suspended)),
        "missing_factor_days": sorted(map(str, quotes.keys() - factors.keys())),
        "fractional_volume": 0,
        "rounded_amount_days": 0,
        "factor_gaps_after_halt": [],
    }
    if diagnostics["missing_open_days"]:
        raise ArchiveValidationError("missing_open_days", **diagnostics)
    if diagnostics["missing_factor_days"]:
        raise ArchiveValidationError("missing_factor_days", **diagnostics)

    bars = []
    after_halt = False
    for day in sorted(opened):
        if day in suspended:
            after_halt = True
            continue
        bar = _bar(code, day, quotes[day], factors[day], diagnostics)
        if bars:
            _check_join(bars[-1], bar, after_halt, diagnostics)
        bars.append(bar)
        after_halt = False
    return bars, diagnostics
