"""Frozen-source dry run. All fixtures are synthetic, with only ten open days."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event

from app.services import ashare_archive as archive
from scripts.audit_archive_interior import BATCHES, TARGETS, audit

KEY = BATCHES[0]
CODE = KEY.split(":")[0]


@pytest.fixture
def frozen(db_session):
    db = db_session
    now = datetime.now(UTC)
    first, last = date(2020, 1, 1), archive.CUTOFF
    listed = date(2000, 1, 4)
    days = sorted(
        set(TARGETS) | {date(2026, 7, d) for d in (1, 3, 9)} | {date(2026, 8, d) for d in (17, 19)}
    )
    db.add(
        archive.Instrument(
            code=CODE,
            name="试验",
            list_date=listed,
            instrument_type="STOCK",
            market="A股",
            status="active",
        )
    )
    db.flush()
    job = archive.Batch(
        batch=KEY,
        code=CODE,
        listed=listed,
        start=first,
        end=last,
        priority=1,
        state="partial",
        available=now,
    )
    daily = []
    basic = []
    factors = []
    for day in days:
        identity = {"trade_date": day.strftime("%Y%m%d"), "ts_code": CODE}
        daily.append(
            {
                **identity,
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10,
                "pre_close": 10,
                "vol": 10.25,
                "amount": 10.25,
                "pct_chg": 0,
            }
        )
        basic.append({**identity, "pe": 10, "pb": 2, "close": 10})
        factors.append({**identity, "adj_factor": 1.2348})
        db.add(archive.Factor(etf_code=CODE, trade_date=day, adj_factor=1.2348, source="tushare"))
        db.add(archive.Fundamental(stock_code=CODE, trade_date=day, pb=2))
        if day not in TARGETS:
            db.add(
                archive.Bar(
                    etf_code=CODE,
                    trade_date=day,
                    open=10,
                    high=11,
                    low=9,
                    close=10,
                    volume=10,
                    amount=10.25,
                    adj_factor=1.2348,
                    pre_close=10,
                    change_pct=0,
                    is_synthetic=False,
                )
            )
    raw = {
        "stock_basic": [
            {
                "name": "试验",
                "list_date": "20000104",
                "list_status": "L",
                "exchange": "SZSE",
                "ts_code": CODE,
            }
        ],
        "trade_cal": [
            {"cal_date": d.strftime("%Y%m%d"), "is_open": int(d in days), "exchange": "SZSE"}
            for d in (first + timedelta(days=n) for n in range((last - first).days + 1))
        ],
        "daily": daily,
        "daily_basic": basic,
        "suspend_d": [],
        "adj_factor": factors,
    }
    archive.freeze(job, raw, now)
    db.add(job)
    db.commit()
    return db, job, raw


def test_bounded_reads_only_and_idempotent(frozen, monkeypatch):
    db, job, raw = frozen
    monkeypatch.setattr(archive, "fetch", lambda *_: pytest.fail("upstream"))
    monkeypatch.setattr(archive, "publish", lambda *_: pytest.fail("production write"))
    statements = []

    def capture(*args):
        statements.append(args[2].lstrip().split()[0].upper())

    event.listen(db.bind, "before_cursor_execute", capture)
    try:
        result = audit(db, KEY)
        assert audit(db, KEY) == result
        assert set(statements) == {"SELECT"}
        assert result["eligible_quotes"] == result["eligible_null_fills"] == 5
        assert [len(r["days"]) for r in result["runs"]] == [1, 3, 1]
        assert result["runs"][1]["anchors"] == ["2026-07-03", "2026-07-09"]
        assert result["runs"][0]["valuation"][str(TARGETS[0])]["nulls_with_source"] == ["pe"]
    finally:
        event.remove(db.bind, "before_cursor_execute", capture)


@pytest.mark.parametrize(
    "problem,expected",
    [
        ("digest", "snapshot_digest"),
        ("code", "code_mismatch"),
        ("calendar", "incomplete_calendar"),
        ("invalid_price", "invalid_ohlc"),
        ("empty_volume", "invalid_number"),
    ],
)
def test_corrupt_slice_rejected_before_comparison(frozen, problem, expected):
    db, job, raw = frozen
    if problem == "digest":
        job.sha256 = "a" * 64
    else:
        if problem == "code":
            raw["daily"][1]["ts_code"] = "000002.SZ"
        elif problem == "calendar":
            raw["trade_cal"].pop()
        elif problem == "invalid_price":
            raw["daily"][1]["high"] = 8
        else:
            raw["daily"][1]["vol"] = 0
        archive.freeze(job, raw, job.received)
    db.flush()
    with pytest.raises(ValueError, match=expected):
        audit(db, KEY)


def test_anchor_and_three_decimal_rounding_hold_entire_run(frozen):
    db, job, raw = frozen
    db.get(archive.Factor, (CODE, TARGETS[2])).adj_factor = Decimal("1.235")
    db.get(archive.Bar, (CODE, date(2026, 8, 19))).amount = Decimal("10.24")
    db.get(archive.Fundamental, (CODE, TARGETS[0])).pb = Decimal(3)
    db.flush()
    result = audit(db, KEY)
    assert result["eligible_quotes"] == 1 and result["eligible_null_fills"] == 0
    assert result["runs"][1]["hold"] == ["three_decimal_history"]
    assert result["runs"][2]["hold"] == ["anchor_fields"]
    assert result["runs"][0]["valuation"][str(TARGETS[0])]["conflicts"] == ["pb"]


def test_missing_history_stop_and_no_left_anchor(frozen):
    db, job, raw = frozen
    db.delete(db.get(archive.Bar, (CODE, date(2026, 7, 1))))
    db.delete(db.get(archive.Factor, (CODE, TARGETS[2])))
    raw["suspend_d"] = [
        {"ts_code": CODE, "trade_date": "20260818", "suspend_timing": None, "suspend_type": "S"}
    ]
    archive.freeze(job, raw, job.received)
    db.flush()
    r = audit(db, KEY)
    assert not r["eligible_quotes"]
    assert "missing_anchor" in r["runs"][0]["hold"]
    assert "missing_trusted_history" in r["runs"][1]["hold"]
    assert "suspension_or_resumption" in r["runs"][2]["hold"]


def test_amount_previous_close_and_non_trading_material(frozen):
    db, job, raw = frozen
    raw["daily"][1]["amount"] = 1000
    # A one-cent discrepancy is tolerated by broad historical validation.
    # It still fails this narrow same-factor repair where no action is expected.
    raw["daily"][3].update(pre_close=10.01, pct_chg=-0.0999)
    raw["daily_basic"] = [r for r in raw["daily_basic"] if r["trade_date"] != "20260818"]
    archive.freeze(job, raw, job.received)
    db.flush()
    result = audit(db, KEY)
    assert result["eligible_quotes"] == 1 and not result["eligible_null_fills"]
    assert result["runs"][0]["hold"] == ["amount_outside_price_range"]
    assert result["runs"][1]["hold"] == ["previous_close"]
    assert result["runs"][2]["valuation"]["2026-08-18"]["hold"] == "source_missing"
