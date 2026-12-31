"""Isolated Tushare archive validation. No live provider calls."""

import json
from datetime import date
from decimal import Decimal

import pytest

from app.services.ashare_archive_fund import FUND_FIELDS, fund_patch, validate_fund

CODE = "600000.SH"
START, END = date(2000, 1, 4), date(2000, 1, 7)


def _entry(day="20000104", **values):
    return {"ts_code": CODE, "trade_date": day, "close": 25.57, **values}


def _validate(basic, daily=None):
    return validate_fund(
        CODE,
        START,
        END,
        {"daily": [_entry(vol=100)] if daily is None else daily, "daily_basic": basic},
    )


def test_native_units_distinct_pe_turnover_sorted_and_json_receipt():
    first = _entry(pe=52.7, turnover_rate=1.405, pe_ttm=None, pb=16.05)
    second = _entry(
        "20000105",
        turnover_rate_f=2.3321,
        turnover_rate=1.765,
        volume_ratio=0,
        pe=59.2,
        pe_ttm=71.7023,
        pb=-7.1,
        total_share=241000,
        float_share=32000,
        free_share=22000,
        total_mv=6162370,
        circ_mv=818240,
    )
    rows, diag = _validate([second, first], [_entry("20000105"), _entry()])
    assert list(rows[0]) == ["stock_code", "trade_date", *FUND_FIELDS]
    assert rows[0]["trade_date"] == START
    assert rows[0]["pe"] == Decimal("52.7000")
    assert rows[0]["turnover_rate"] == Decimal("1.4050")
    assert rows[0]["turnover_rate_f"] is rows[0]["pe_ttm"] is None
    assert rows[1]["stock_code"] == CODE
    for field in FUND_FIELDS:
        assert rows[1][field] == Decimal(str(second[field]))
    assert diag["nonnull"]["pe"] == 2
    assert diag["nonnull"]["pe_ttm"] == 1
    assert diag["nonnull"]["turnover_rate"] == 2
    assert diag["nonnull"]["turnover_rate_f"] == 1
    assert diag["earliest"]["pe"] == "2000-01-04"
    assert diag["earliest"]["pe_ttm"] == "2000-01-05"
    assert diag["earliest"]["turnover_rate"] == "2000-01-04"
    assert diag["earliest"]["turnover_rate_f"] == "2000-01-05"
    assert diag["archive_only"] == ["ps_ttm", "dv_ttm"]
    assert diag["unsupported"] == ["dv_ttm", "ps_ttm"]
    assert json.loads(json.dumps(diag, allow_nan=False)) == diag


def test_independent_fields_and_legacy_null_fill():
    [row], diag = _validate([_entry(pe="-9999999999.9999", turnover_rate=0)])
    assert row["pe"] == Decimal("-9999999999.9999")
    assert row["turnover_rate"] == Decimal("0")
    assert row["pe_ttm"] is row["turnover_rate_f"] is None
    assert diag["gaps"] == 0
    legacy = {**row, "pe": None, "turnover_rate": None, "pe_ttm": 10, "turnover_rate_f": 2}
    patch, conflicts = fund_patch(legacy, row)
    assert patch == {"pe": row["pe"], "turnover_rate": row["turnover_rate"]}
    assert not conflicts
    assert fund_patch({**legacy, **patch}, row) == ({}, [])
    [other], _ = _validate([_entry(pe_ttm=-3, turnover_rate_f=2)])
    assert other["pe"] is other["turnover_rate"] is None


def test_gaps_no_trade_and_all_null_are_distinct():
    daily = [_entry(), _entry("20000105", vol=0), _entry("20000106")]
    basic = [_entry(ps_ttm=12, pb=None), _entry("20000105", pb=20), _entry("20000107", pb=21)]
    rows, diag = _validate(basic, daily)
    assert not rows
    assert diag["trade_days"] == diag["gaps"] == 2
    assert diag["empty_dates"] == ["2000-01-04"]
    assert diag["no_trade_dates"] == ["2000-01-05", "2000-01-07"]
    assert diag["gap_dates"] == ["2000-01-04", "2000-01-06"]
    assert "pb" not in diag["unsupported"]
    assert diag["nonnull"]["pb"] == 0
    assert diag["earliest"]["pb"] is None
    assert _validate([])[1]["gaps"] == 1
    assert _validate([], [])[1]["gaps"] == 0
    with pytest.raises(ValueError, match="missing daily_basic"):
        validate_fund(CODE, START, END, {"daily": daily})
    with pytest.raises(ValueError, match="invalid record"):
        _validate([None])


@pytest.mark.parametrize("api", ["daily", "daily_basic"])
@pytest.mark.parametrize(
    "bad",
    [
        {"ts_code": "000001.SZ"},
        {"trade_date": "20000103"},
        {"trade_date": "20000108"},
        {"trade_date": "2000015"},
        {"trade_date": 20000104},
        {"trade_date": "20000132"},
        {"close": 25.58},
        {"close": None},
        {"close": 0},
    ],
)
def test_rejects_wrong_identity_date_or_close(api, bad):
    snapshots = {"daily": [_entry()], "daily_basic": [_entry(pb=1)]}
    snapshots[api][0].update(bad)
    with pytest.raises(ValueError):
        validate_fund(CODE, START, END, snapshots)


@pytest.mark.parametrize(
    "bad",
    [
        {"pb": "NaN"},
        {"volume_ratio": "Infinity"},
        {"pe_ttm": False},
        {"pe": "-9999999999.99995"},
        {"turnover_rate": -0.01},
        {"turnover_rate": "10000000000"},
        {"circ_mv": -1},
        {"turnover_rate_f": -0.01},
        {"total_share": 0},
        {"total_mv": "0.00001"},
        {"turnover_rate_f": "9999.99995"},
        {"pb": "100000000"},
        {"total_mv": "100000000000000"},
    ],
)
def test_bad_values_rejected_before_writing(bad):
    with pytest.raises(ValueError):
        _validate([_entry(**bad)])


def test_identical_overlap_is_idempotent_but_conflicting_duplicates_fail():
    first = _entry(pb=2)
    rows, diag = _validate([first, first.copy()], [_entry(), _entry()])
    assert len(rows) == 1
    assert diag["duplicates"] == {"daily": 1, "daily_basic": 1}
    with pytest.raises(ValueError, match="conflicting duplicate"):
        _validate([first, {**first, "turnover_rate": 2}])
    with pytest.raises(ValueError, match="conflicting duplicate"):
        _validate([first], [_entry(), _entry(vol=2)])


def test_patch_only_missing_values_ignores_nulls_preserves_conflicts():
    [row], _ = _validate([_entry(pe_ttm="12.34565", pb=3.2, volume_ratio=0)])
    existing = {**row, "pe_ttm": None, "pb": 3.1, "total_share": 100, "volume_ratio": None}
    patch, conflicts = fund_patch(existing, row)
    assert patch == {"pe_ttm": Decimal("12.3457"), "volume_ratio": Decimal("0")}
    assert conflicts == ["pb"]
    assert existing["pb"] == 3.1 and existing["pe_ttm"] is None
    assert fund_patch({**existing, **patch}, row) == ({}, ["pb"])
    with pytest.raises(ValueError, match="identity"):
        fund_patch({**existing, "trade_date": END}, row)
    with pytest.raises(ValueError, match="identity"):
        fund_patch({**existing, "stock_code": "600519.SH"}, row)
