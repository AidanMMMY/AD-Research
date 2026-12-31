"""Opt-in archive transaction, scope and failure tests, without network access."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_current_user, get_db
from app.api.v1.stock_fundamentals import router
from app.services import ashare_archive as a

CODE = "600000.SH"
FIRST = date(2009, 12, 31)
ANCHOR = date(2010, 1, 4)


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    from app.core.database import Base

    engine = create_engine("sqlite:///" + str(tmp_path / "archive.sqlite"))
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(a, "SessionLocal", sessions)
    with sessions.begin() as db:
        db.add(
            a.Instrument(
                code=CODE,
                name="浦发银行",
                list_date=date(1999, 11, 10),
                instrument_type="STOCK",
                market="A股",
            )
        )
        db.flush()
        db.add(
            a.Bar(
                etf_code=CODE,
                trade_date=ANCHOR,
                open=10,
                close=10,
                high=11,
                low=9,
                pre_close=10,
                adj_factor=2,
            )
        )
        db.add(a.Fundamental(stock_code=CODE, trade_date=date(2026, 12, 29), pb=3))
        db.flush()
        assert a.seed(db) == {"queued": 1}
        db.flush()
        db.get(a.Batch, a.PILOT).start = FIRST
    quotes = [{"trade_date": s, "ts_code": CODE} for s in ["20091231", "20100104"]]
    raw = {
        "stock_basic": [
            {
                "ts_code": CODE,
                "list_date": "19991110",
                "list_status": "L",
                "name": "浦发银行",
                "exchange": "SSE",
            }
        ],
        "trade_cal": [
            {
                "exchange": "SSE",
                "cal_date": d.strftime("%Y%m%d"),
                "is_open": int(d in (FIRST, ANCHOR)),
            }
            for d in [FIRST + timedelta(days=i) for i in range(9)]
        ],
        "daily": [
            {
                **x,
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10,
                "vol": 50.2,
                "amount": 50.2,
                "pre_close": 10,
                "pct_chg": 0,
            }
            for x in quotes
        ],
        "suspend_d": [],
        "adj_factor": [{**x, "adj_factor": 2} for x in quotes],
        "daily_basic": [
            {
                **x,
                "close": 10,
                "turnover_rate": 1,
                "turnover_rate_f": 2,
                "pe": 12,
                "pe_ttm": None,
                "pb": 1.6,
            }
            for x in quotes
        ],
    }
    monkeypatch.setattr(a, "fetch", lambda *args: raw)
    yield sessions, raw
    engine.dispose()


def test_job_atomic_idempotent_adjacent_and_date_read(pilot):
    sessions, _ = pilot
    result = a.run_next()
    assert result["bars"] == result["history"] == result["funds"] == 1
    assert a.run_next()["status"] == "empty"
    with sessions.begin() as db:
        assert not a.seed(db)
        j = db.get(a.Batch, a.PILOT)
        assert a.publish(db, j)["bars"] == 0
        assert a.publish(db, j)["funds"] == 0
        assert db.get(a.Bar, (CODE, ANCHOR)).adj_factor == 2
        assert db.get(a.Factor, (CODE, FIRST)).source == "ts:" + j.sha256[:16]
        assert db.get(a.Factor, (CODE, ANCHOR)) is None
        assert a.seed(db, pilot_only=False) == {"queued": 2}
    app = FastAPI()
    app.include_router(router)

    def session():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = session
    with TestClient(app) as client:
        path = f"/{CODE}/history?start_date=2009-12-31&end_date="
        assert client.get(path + "2010-01-04").status_code in (401, 403)
        app.dependency_overrides[get_current_user] = lambda: {"id": 0}
        assert client.get(path + "2011-01-01").status_code == 422
        assert client.get(path + "2009-12-30").status_code == 422
        rows = client.get(path + "2010-01-04").json()["items"]
        assert len(rows) == 1
        assert rows[0]["trade_date"] == str(FIRST)
        assert rows[0]["pe"] == 12 and rows[0]["pe_ttm"] is None
        assert rows[0]["turnover_rate"] == 1 and rows[0]["turnover_rate_f"] == 2


@pytest.mark.parametrize("issue", ["identity", "factor", "source", "old", "conflict"])
def test_unsafe_insert_never_touches_price_or_overwrites(pilot, issue):
    sessions, raw = pilot
    with sessions.begin() as db:
        if issue == "identity":
            raw["stock_basic"][0]["list_date"] = "19991010"
        if issue == "factor":
            raw["adj_factor"] = []
        if issue == "source":
            raw["daily_basic"][0]["close"] = 8
        if issue == "old":
            db.get(a.Bar, (CODE, ANCHOR)).adj_factor = 1
        if issue == "conflict":
            db.add(a.Factor(etf_code=CODE, trade_date=FIRST, adj_factor=1))
    assert a.run_next()["status"] in ("held", "partial")
    with sessions.begin() as db:
        assert db.get(a.Bar, (CODE, FIRST)) is None
        assert db.get(a.Fundamental, (CODE, FIRST)) is None
        assert db.get(a.Batch, a.PILOT).snapshot
        with pytest.raises(ValueError):
            a.seed(db, pilot_only=False)


def test_database_failure_rolls_back_and_resumes_from_frozen_snapshot(pilot, monkeypatch):
    sessions, _ = pilot
    orig = a._insert

    def fail(db, model, rows):
        if model is a.Fundamental:
            raise IntegrityError("simulate", {}, Exception())
        orig(db, model, rows)

    monkeypatch.setattr(a, "_insert", fail)
    assert a.run_next()["status"] == "queued"
    with sessions.begin() as db:
        assert db.get(a.Bar, (CODE, FIRST)) is None
        assert db.get(a.Factor, (CODE, FIRST)) is None
        db.get(a.Batch, a.PILOT).available = datetime.now(UTC) - timedelta(minutes=1)
    monkeypatch.setattr(a, "_insert", orig)
    monkeypatch.setattr(a, "fetch", lambda *args: pytest.fail("re-request"))
    assert a.run_next()["status"] == "done"


def test_rate_wait_and_pause(pilot, monkeypatch):
    sessions, _ = pilot

    def timeout(*args):
        raise a.ArchiveSourceError("rate:daily:429", 3600)

    monkeypatch.setattr(a, "fetch", timeout)
    assert a.run_next()["status"] == "queued"
    assert a.run_next()["status"] == "cooldown"
    with sessions.begin() as db:
        assert db.scalar(select(a.Batch.attempts).where(a.Batch.batch == a.PILOT)) == 1
        db.get(a.Batch, a.CONTROL).state = "paused"
    assert a.run_next()["status"] == "inactive"


def test_resume_only_exact_amount_failure_once_without_provider(pilot, monkeypatch):
    sessions, raw = pilot
    raw["daily"][0]["amount"] = 1645152.04392
    issue = {"reason": "invalid_number", "detail": {"field": "amount"}}
    with sessions.begin() as db:
        j = db.get(a.Batch, a.PILOT)
        a.freeze(j, raw, datetime.now(UTC))
        frozen = j.sha256
        j.state, j.attempts = "held", 1
        j.receipt = {"reason": "invalid_number", "detail": {"field": "vol"}}
        db.get(a.Batch, a.CONTROL).state = "active"
    monkeypatch.setattr(a, "fetch", lambda *args: pytest.fail("attempted network"))
    assert a.run_next(resume_amount=a.PILOT)["status"] == "not_eligible"
    with sessions.begin() as db:
        db.get(a.Batch, a.PILOT).receipt = issue
    assert a.run_next(resume_amount="missing")["status"] == "not_eligible"
    assert a.run_next(resume_amount=a.PILOT)["status"] == "done"
    assert a.run_next(resume_amount=a.PILOT)["status"] == "not_eligible"
    with sessions() as db:
        j = db.get(a.Batch, a.PILOT)
        assert j.sha256 == frozen and j.attempts == 2
        assert j.receipt["resumed_from"] == issue
        assert j.receipt["prices"]["rounded_amount_days"] == 1
        assert db.get(a.Batch, a.CONTROL).receipt["runs"] == 1
