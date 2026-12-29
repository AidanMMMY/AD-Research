from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import select

from app.models.discovery_edition import DiscoveryEdition
from app.models.etf import AdjFactorHistory, ETFInfo, InstrumentDailyBar
from app.models.etl import ETLLog
from app.scripts import discovery_coverage as coverage
from app.services.discovery_editions import sessions

NOW = datetime(2026, 12, 29, 0, 30, tzinfo=UTC)
WEEK = date(2026, 12, 21)
DAY = date(2026, 11, 25)
CODE = "600000.SH"


@pytest.fixture
def stock(db_session):
    db_session.add(ETFInfo(code=CODE, name="Test", market="A股", instrument_type="STOCK"))
    db_session.flush()
    db_session.add(
        AdjFactorHistory(etf_code=CODE, trade_date=DAY, adj_factor=1.75, source="tushare")
    )
    db_session.flush()
    return db_session


def response(day, **change):
    return pd.DataFrame(
        [
            {
                "ts_code": CODE,
                "trade_date": day.strftime("%Y%m%d"),
                "open": 10,
                "high": 12,
                "low": 9,
                "close": 11,
                "vol": 123.45,
                "amount": 100,
                "pre_close": 10,
                "pct_chg": 10,
            }
            | change
        ]
    )


def test_preflight_and_repair_keep_frozen_issue_unchanged(stock, monkeypatch):
    calls = []
    monkeypatch.setattr(coverage, "_fetch", lambda day: calls.append(day) or response(day))
    db = stock
    dates = sessions("A股", WEEK)
    db.add_all(
        InstrumentDailyBar(
            etf_code=CODE, trade_date=d, volume=100, close=10 if d < DAY else 11, adj_factor=1.75
        )
        for d in dates
        if d != DAY
    )
    db.add(DiscoveryEdition(week=WEEK, market="A股", published_at=NOW, content={"eligible": 0}))
    db.commit()
    before = coverage.audit(db, "A股", WEEK)
    assert before["dry_run"] and before["status"] == "already_published_untouched"
    assert before["missing_valid_bars"] == [DAY.isoformat()]
    assert DAY.isoformat() in before["current_reason"]
    assert before["current_eligible"] == 0
    assert calls == []
    receipt = coverage.repair_day(db, WEEK, DAY, now=NOW)
    db.commit()
    assert receipt["inserted"] == 1
    assert db.scalar(select(ETLLog)).extra_data == receipt
    row = db.get(InstrumentDailyBar, (CODE, DAY))
    assert row.volume == 123 and row.adj_factor == 1.75 and not row.is_synthetic
    after = coverage.audit(db, "A股", WEEK)
    assert after["missing_valid_bars"] == []
    assert after["current_eligible"] == 1
    assert after["frozen_eligible"] == 0
    with pytest.raises(ValueError, match="existing bars"):
        coverage.repair_day(db, WEEK, DAY, now=NOW)
    assert calls == [DAY]


@pytest.mark.parametrize(
    "change",
    [
        {"trade_date": "20261124"},
        {"ts_code": "000001.SZ"},
        {"high": 10},
        {"close": float("nan")},
        {"vol": 0},
        {"amount": -1},
        {"pct_chg": float("inf")},
    ],
)
def test_reject_unusable_response(stock, monkeypatch, change):
    monkeypatch.setattr(coverage, "_fetch", lambda day: response(day, **change))
    with pytest.raises(ValueError):
        coverage.repair_day(stock, WEEK, DAY, now=NOW)
    assert not stock.scalar(select(InstrumentDailyBar))
    assert not stock.scalar(select(ETLLog))


def test_closed_stale_and_missing_factor_skip_source(stock, monkeypatch):
    monkeypatch.setattr(coverage, "_fetch", lambda _: pytest.fail("unexpected request"))
    for week, day in [
        (WEEK, date(2026, 12, 26)),
        (WEEK - timedelta(days=7), DAY),
        (WEEK, DAY + timedelta(days=1)),
    ]:
        with pytest.raises(ValueError):
            coverage.repair_day(stock, week, day, now=NOW)


def test_duplicate_batch_fails_closed(stock, monkeypatch):
    monkeypatch.setattr(coverage, "_fetch", lambda day: pd.concat([response(day)] * 2))
    with pytest.raises(ValueError, match="duplicate"):
        coverage.repair_day(stock, WEEK, DAY, now=NOW)
    assert not stock.scalar(select(InstrumentDailyBar))


def test_manual_publication_latest_only_and_never_freezes_gaps(stock):
    db = stock
    assert coverage.audit(db, "A股", WEEK, now=NOW)["status"] == "not_ready"
    with pytest.raises(ValueError, match="latest completed"):
        coverage.publish_missing(db, "A股", WEEK - timedelta(days=7), now=NOW)
    with pytest.raises(ValueError, match="暂停排名"):
        coverage.publish_missing(db, "A股", WEEK, now=NOW)
    assert db.get(DiscoveryEdition, ("A股", WEEK)) is None
    for i in range(10):
        code = f"{i:06d}.SZ"
        db.add(ETFInfo(code=code, name=code, market="A股", instrument_type="STOCK"))
        db.flush()
        db.add_all(
            InstrumentDailyBar(etf_code=code, trade_date=day, close=100 + j, volume=100)
            for j, day in enumerate(sessions("A股", WEEK))
        )
    db.flush()
    assert coverage.audit(db, "A股", WEEK, now=NOW)["status"] == "ready_to_publish"
    assert coverage.publish_missing(db, "A股", WEEK, now=NOW) == 1
    db.commit()
    assert db.get(DiscoveryEdition, ("A股", WEEK)).content["eligible"] == 10
    assert db.get(DiscoveryEdition, ("US", WEEK)) is None
    db.query(InstrumentDailyBar).delete()
    assert coverage.publish_missing(db, "A股", WEEK, now=NOW) == 0
    db.commit()
    assert db.get(DiscoveryEdition, ("A股", WEEK)).content["eligible"] == 10


@pytest.mark.parametrize(
    "flags",
    [
        ["--apply-day", DAY.isoformat(), "--publish-missing"],
        ["--market", "US", "--apply-day", DAY.isoformat()],
        ["--publish-missing"],
    ],
)
def test_cli_disallows_implicit_or_combined_writes(monkeypatch, flags):
    monkeypatch.setattr("sys.argv", ["discovery_coverage", *flags])
    with pytest.raises(SystemExit) as exc:
        coverage.main()
    assert exc.value.code == 2
