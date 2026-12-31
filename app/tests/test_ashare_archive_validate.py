"""Offline checks for a single listing-bounded raw A-share archive slice."""

import json
from copy import deepcopy
from datetime import date
from decimal import Decimal

import pytest

from app.services.ashare_archive_validate import ArchiveValidationError, validate_prices

CODE = "600000.SH"
START, END = date(2000, 1, 3), date(2000, 1, 6)


def _slice():
    def item(day, **kw):
        return {"ts_code": CODE, "trade_date": f"2000010{day}", **kw}

    return {
        "trade_cal": [
            {"exchange": "SSE", "cal_date": f"2000010{i}", "is_open": int(i != 3)}
            for i in range(6, 2, -1)
        ],
        "daily": [
            item(
                i,
                open=10,
                low=9,
                high=11,
                close=10,
                pre_close=10,
                pct_chg=0,
                vol=lots,
                amount=123.012,
            )
            for i, lots in ((6, 123.99), (4, 120))
        ],
        "adj_factor": [item(i, adj_factor="1.23123456") for i in (4, 6, 5)],
        "suspend_d": [item(i, suspend_type="S", suspend_timing=None) for i in (5, 4)],
    }


def _validate(snap):
    return validate_prices(CODE, START, END, snap)


def test_sorted_exact_units_suspended_day_and_repeatability():
    snap = _slice()
    original = deepcopy(snap)
    bars, diag = _validate(snap)
    assert snap == original
    assert _validate(snap) == (bars, diag)
    assert [bar["trade_date"].day for bar in bars] == [4, 6]
    assert bars[-1] == {
        "etf_code": CODE,
        "trade_date": END,
        "open": Decimal(10),
        "low": Decimal(9),
        "high": Decimal(11),
        "close": Decimal(10),
        "pre_close": Decimal(10),
        "change_pct": Decimal(0),
        "volume": 123,
        "amount": Decimal("123.012"),
        "adj_factor": Decimal("1.23123456"),
        "is_synthetic": False,
    }
    assert diag["fractional_volume"] == diag["suspension_with_quotes"] == 1
    assert diag["open_days"] == 3
    assert diag["quoted_days"] == 2
    assert diag["suspended_days"] == 1
    assert not diag["missing_open_days"] and not diag["missing_factor_days"]
    json.dumps(diag)


@pytest.mark.parametrize("gap", ["intraday", "no_s", "resumption", "same_day_resumption"])
def test_halts_cannot_mask_missing_quote(gap):
    snap = _slice()
    halt = snap["suspend_d"][0]
    if gap == "intraday":
        halt["suspend_timing"] = "09:30-10:30"
    elif gap == "no_s":
        snap["suspend_d"].clear()
    elif gap == "resumption":
        halt["suspend_type"] = "R"
    else:
        snap["suspend_d"].append({**halt, "suspend_type": "R"})
    with pytest.raises(ArchiveValidationError, match="missing_open_days") as exc:
        _validate(snap)
    assert exc.value.diagnostics["missing_open_days"] == ["2000-01-05"]
    json.dumps(exc.value.diagnostics)


def test_factor_cannot_be_carried_forward_or_pulled_from_halt():
    snap = _slice()
    snap["adj_factor"].pop(1)
    with pytest.raises(ArchiveValidationError, match="missing_factor_days") as exc:
        _validate(snap)
    assert exc.value.diagnostics["missing_factor_days"] == ["2000-01-06"]


def test_closed_or_suspended_only_is_a_valid_empty_slice():
    snap = _slice()
    snap["trade_cal"] = snap["trade_cal"][1:]
    snap["daily"] = []
    snap["adj_factor"] = []
    bars, diag = validate_prices(CODE, START, date(2000, 1, 5), snap)
    assert not bars and diag["open_days"] == diag["suspended_days"] == 2


@pytest.mark.parametrize(
    ("api", "field", "value", "reason"),
    [
        ("trade_cal", "exchange", "SZSE", "calendar_exchange"),
        ("trade_cal", "is_open", 2, "invalid_calendar"),
        ("trade_cal", "cal_date", "20000105", "invalid_calendar"),
        ("daily", "trade_date", "20000103", "closed_day"),
        ("daily", "trade_date", "20000104", "duplicate_quote"),
        ("daily", "trade_date", "20000107", "outside_window"),
        ("daily", "trade_date", "20000230", "invalid_date"),
        ("daily", "ts_code", "600001.SH", "code_mismatch"),
        ("adj_factor", "ts_code", "600000.SZ", "code_mismatch"),
        ("adj_factor", "trade_date", "20000106", "duplicate_factor"),
        ("adj_factor", "adj_factor", 0, "invalid_number"),
        ("adj_factor", "adj_factor", "1.123456789", "invalid_number"),
        ("adj_factor", "adj_factor", float("nan"), "invalid_number"),
        ("suspend_d", "ts_code", "600001.SH", "code_mismatch"),
        ("suspend_d", "suspend_type", "", "invalid_suspension"),
        ("daily", "pre_close", 0, "invalid_number"),
        ("daily", "low", -1, "invalid_number"),
        ("daily", "open", 11.1, "invalid_ohlc"),
        ("daily", "close", 8.9, "invalid_ohlc"),
        ("daily", "high", 100000000, "invalid_number"),
        ("daily", "vol", 2**63, "invalid_volume"),
        ("daily", "vol", 0, "invalid_number"),
        ("daily", "amount", float("inf"), "invalid_number"),
        ("daily", "amount", None, "invalid_number"),
        ("daily", "pct_chg", 0.01, "pct_mismatch"),
    ],
)
def test_reject_entire_slice(api, field, value, reason):
    snap = _slice()
    snap[api][0][field] = value
    with pytest.raises(ValueError, match=reason):
        _validate(snap)


def test_calendar_must_include_closed_days_and_suspension_response_required():
    snap = _slice()
    snap["trade_cal"].pop()
    with pytest.raises(ValueError, match="incomplete_calendar"):
        _validate(snap)
    snap = _slice()
    del snap["suspend_d"]
    with pytest.raises(ValueError, match="invalid_snapshot"):
        _validate(snap)


def test_real_split_and_legacy_percent_rounding():
    snap = _slice()
    snap["adj_factor"][1]["adj_factor"] = "2.46246912"
    snap["daily"][0].update(open=5, low=5, high=6, close=5.1, pre_close=5, pct_chg=2)
    snap["daily"][1].update(pre_close=9.83, pct_chg=1.73)
    bars, diag = _validate(snap)
    assert bars[1]["pre_close"] == 5
    assert bars[0]["change_pct"] == Decimal("1.73")
    assert not diag["factor_gaps_after_halt"]


@pytest.mark.parametrize(("first", "last"), [(7.5546, 0.87373790), (0.94206771, 8.1454)])
def test_basis_cliffs_rejected_even_across_a_halt(first, last):
    snap = _slice()
    snap["adj_factor"][0]["adj_factor"] = first
    snap["adj_factor"][1]["adj_factor"] = last
    with pytest.raises(ValueError, match="factor_discontinuity"):
        _validate(snap)


def test_changed_factor_with_unadjusted_reference_flagged_only_after_halt():
    snap = _slice()
    snap["adj_factor"][1]["adj_factor"] = "1.6006"
    assert _validate(snap)[1]["factor_gaps_after_halt"] == ["2000-01-06"]
    snap["daily"].append({**snap["daily"][1], "trade_date": "20000105"})
    with pytest.raises(ValueError, match="factor_discontinuity"):
        _validate(snap)


@pytest.mark.parametrize(
    ("exact", "expected"),
    [(1645152.04392, "1645152.0439"), ("9.00005", "9.0001"), ("9.00004", "9.0000")],
)
def test_amount_in_thousand_yuan_keeps_source_fen(exact, expected):
    snap = _slice()
    snap["daily"][0]["amount"] = exact
    bars, diagnostics = _validate(snap)
    assert bars[-1]["amount"] == Decimal(expected)
    assert diagnostics["rounded_amount_days"] == 1
    assert snap["daily"][0]["amount"] == exact


@pytest.mark.parametrize("amount", ["0.00001", "1.000001", "-4.12556", "99999999999999.99995"])
def test_no_zero_sub_fen_or_rounded_overflow(amount):
    snap = _slice()
    snap["daily"][0]["amount"] = amount
    with pytest.raises(ArchiveValidationError, match="invalid_number"):
        _validate(snap)
