"""Offline regression for an insert-only global index prefix."""

from copy import deepcopy
from datetime import date
from unittest.mock import Mock

import pandas as pd
import pytest
from sqlalchemy import insert

from app.models.global_index_bar import GlobalIndexDailyBar
from scripts import backfill_global_history as tool

CODE = "global_sp500"
START = date(2011, 1, 1)


@pytest.fixture
def bundle(db_session):
    days = pd.bdate_range("2011-01-03", periods=65).strftime("%Y-%m-%d").tolist()
    days.remove("2011-01-17")
    bars = [
        {
            "code": CODE,
            "trade_date": day,
            "open": 101.5,
            "high": 103.1,
            "low": 100.0,
            "close": 102.123456789,
            "volume": None if i == 1 else 100 + i,
            "source": "yfinance",
        }
        for i, day in enumerate(days)
    ]
    db_session.execute(
        insert(GlobalIndexDailyBar.__table__),
        [{**bar, "trade_date": date.fromisoformat(bar["trade_date"])} for bar in bars[4:]],
    )
    db_session.commit()
    old = tool.read_history(db_session, CODE)
    shared = {**tool.identity(CODE), "start": START.isoformat(), "end": days[-1]}
    snap = {**shared, "source": "yfinance", "interval": "1d", "auto_adjust": True, "rows": bars}
    sessions = {**shared, "dates": days, "reference": "synthetic"}
    return old, snap, sessions


def test_prepend_and_replay(db_session, bundle):
    old, snap, sessions = bundle
    report, _ = tool.plan(CODE, START, *bundle)
    assert report["count"] == 4 and report["missing_volume"] == 1
    assert tool.read_history(db_session, CODE) == old
    args = (db_session, CODE, START, snap, sessions, report["plan_sha256"])
    applied = tool.apply_plan(*args)
    db_session.commit()
    assert applied["total"] == 64 and applied["fetched_at"]
    assert tool.read_history(db_session, CODE)[4:] == old
    assert tool.apply_plan(*args)["status"] == "empty"


@pytest.mark.parametrize(
    "key,value",
    [
        ("trade_date", "2011-01-04"),
        ("volume", -1),
        ("volume", 2.5),
        ("close", float("nan")),
        ("high", 101),
        ("low", 0),
        ("open", float("inf")),
        ("code", "global_ndx"),
        ("source", "fred"),
    ],
)
def test_bad_prefix(bundle, key, value):
    bundle[1]["rows"][0][key] = value
    with pytest.raises(ValueError):
        tool.plan(CODE, START, *bundle)


def test_calendar_and_volume_fail_closed(bundle):
    old, snap, sessions = bundle
    assert "plan_sha256" not in tool.plan(CODE, START, old, snap)[0]
    sessions["dates"].pop(0)
    report, _ = tool.plan(CODE, START, *bundle)
    assert report["status"] == "calendar_mismatch" and "plan_sha256" not in report
    sessions["dates"].insert(0, "2011-01-03")
    for r in snap["rows"][5:]:
        r["volume"] = None
    assert tool.plan(CODE, START, *bundle)[0]["status"] == "volume_mismatch"


def test_wrong_ticker_and_overlap(bundle):
    old, snap, sessions = bundle
    with pytest.raises(ValueError, match="identity"):
        tool.plan(CODE, START, old, {**snap, "ticker": "^NDX"}, sessions)
    snap["rows"][4]["open"] += 0.02
    with pytest.raises(ValueError, match="overlap OHLC"):
        tool.plan(CODE, START, *bundle)


def test_plan_stale(db_session, bundle):
    old, snap, sessions = bundle
    token = tool.plan(CODE, START, *bundle)[0]["plan_sha256"]
    changed = deepcopy(snap)
    changed["rows"][0]["open"] += 0.1
    with pytest.raises(ValueError, match="plan changed"):
        tool.apply_plan(db_session, CODE, START, changed, sessions, token)
    assert tool.read_history(db_session, CODE) == old


def test_readback_failure_rolls_back(db_session, bundle, monkeypatch):
    old, snap, sessions = bundle
    token = tool.plan(CODE, START, *bundle)[0]["plan_sha256"]
    original = tool.read_history
    monkeypatch.setattr(tool, "read_history", Mock(side_effect=[old, old]))
    with pytest.raises(ValueError, match="history changed"):
        tool.apply_plan(db_session, CODE, START, snap, sessions, token)
    db_session.rollback()
    assert original(db_session, CODE) == old


def test_exchange_day_preserved(monkeypatch):
    import yfinance as yf

    frame = pd.DataFrame(
        {"Open": [3], "High": [4], "Low": [2], "Close": [3], "Volume": [0]},
        index=pd.DatetimeIndex(["2011-01-04"], tz="Asia/Tokyo"),
    )
    ticker = Mock()
    ticker.return_value.history.return_value = frame
    monkeypatch.setattr(yf, "Ticker", ticker)
    snap = tool.snapshot("global_n225", START, date(2011, 1, 4))
    assert snap["rows"][0]["trade_date"] == "2011-01-04" and snap["rows"][0]["volume"] is None
    assert ticker.return_value.history.call_args.kwargs["end"] == "2011-01-05"
    with pytest.raises(ValueError, match="timezone"):
        tool.snapshot(CODE, START, date(2011, 1, 4))
    assert tool.floor_date("global_asx") == date(2000, 4, 3)
    assert tool.check_registry("global_ndx").ticker == "^NDX"
    assert tool.check_registry("global_nasdaq").ticker == "^IXIC"


def test_discrepancies_must_be_reviewed_and_never_filled(bundle):
    old, snap, sessions = bundle
    dates = pd.bdate_range("2010-01-01", periods=245).strftime("%Y-%m-%d").tolist()
    start = date(2010, 1, 1)
    sessions.update(start=start.isoformat(), dates=dates + sessions["dates"])
    snap.update(
        start=start.isoformat(),
        rows=[{**snap["rows"][0], "trade_date": day} for day in dates[1:]] + snap["rows"],
    )
    assert tool.plan(CODE, start, old, snap, sessions)[0]["status"] == "calendar_mismatch"
    sessions["reviewed_discrepancies"] = {"missing": dates[:1], "exclude": []}
    report, rows = tool.plan(CODE, start, old, snap, sessions)
    assert report["partial_calendar"] and report["plan_sha256"]
    assert rows[0]["trade_date"] == report["first"] == dates[1]
    sessions["reviewed_discrepancies"]["missing"] = dates[1:2]
    with pytest.raises(ValueError, match="stale"):
        tool.plan(CODE, start, old, snap, sessions)
