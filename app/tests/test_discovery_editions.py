from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.discovery_editions import router
from app.models.discovery_edition import DiscoveryEdition
from app.models.etf import ETFCorporateAction, ETFInfo, InstrumentDailyBar
from app.services.discovery_editions import (
    metrics,
    previous_week,
    publish_weekly,
    select_stories,
    sessions,
)

NOW = datetime(2026, 12, 28, 2, tzinfo=UTC)
WEEK = date(2026, 12, 21)


def test_completed_market_week():
    assert previous_week(NOW) == WEEK
    assert previous_week(datetime(2026, 12, 27, 15, 59, tzinfo=UTC)) == WEEK - timedelta(days=7)
    assert previous_week(datetime(2026, 12, 27, 16, tzinfo=UTC)) == WEEK
    assert sessions("US", WEEK)[-1] == date(2026, 12, 24)
    assert sessions("A股", WEEK)[-1] == date(2026, 12, 25)
    with pytest.raises(ValueError):
        previous_week(datetime(2026, 12, 28))


def test_no_short_samples_and_no_extreme_jumps():
    assert metrics([100.0] * 63) is None
    assert metrics([100.0] * 64) is None
    assert metrics([100.0] * 63 + [170]) is None
    path = list(range(100, 164))
    item = metrics(path)
    assert item["quarter"] == pytest.approx(0.63)
    assert item["month"] == pytest.approx(163 / 142 - 1)
    assert item["without_best"] == pytest.approx(163 / 101 - 1)


def test_disjoint_tie_break_and_cap():
    rows = [
        {
            "code": str(i).zfill(3),
            "month": 0.05,
            "quarter": -0.12 if i < 40 else 0.2,
            "drawdown": -0.12,
            "volatility": 0.10,
        }
        for i in reversed(range(80))
    ]
    steady, recovery = select_stories(rows)
    assert len(steady["items"]) == len(recovery["items"]) == 25
    assert steady["qualified"] == recovery["qualified"] == 40
    assert steady["items"][0]["code"] == "040"
    assert recovery["items"][0]["code"] == "000"


def test_publish_frozen_and_partial(db_session, monkeypatch):
    monkeypatch.setattr("app.api.v1.discovery_editions.previous_week", lambda _: WEEK)
    db = db_session
    days = sessions("US", WEEK)
    for i in range(15):
        code = f"T{i}.US"
        db.add(ETFInfo(code=code, name=code, market="US", instrument_type="STOCK"))
        db.flush()
        for n, day in enumerate(days):
            close = 100 + n if i < 9 else (100 - n if n < 43 else 58 + (n - 42) * 1.5)
            db.add(
                InstrumentDailyBar(
                    etf_code=code,
                    trade_date=day,
                    close=close,
                    volume=0 if i == 14 else 100,
                    is_synthetic=i == 13 and n == 0,
                )
            )
        db.add(
            InstrumentDailyBar(etf_code=code, trade_date=date(2026, 12, 25), close=999, volume=100)
        )
    db.add(
        ETFCorporateAction(etf_code="T12.US", action_date=days[-2], action_type="split", ratio=2)
    )
    db.flush()
    assert publish_weekly(db, now=NOW) == 2
    db.commit()
    us = db.get(DiscoveryEdition, ("US", WEEK)).content
    from fastapi import Response

    from app.api.v1.discovery_editions import preview

    snapshot = preview(Response(), db)
    assert snapshot["markets"]["US"]["eligible"] == 12
    assert snapshot["markets"]["US"]["pick"]["window"][-1] == 163
    assert snapshot["markets"]["US"]["pick"]["without_best"] == pytest.approx(163 / 101 - 1)
    assert snapshot["markets"]["A股"]["pick"] is None
    assert us["eligible"] == 12
    assert us["excluded"] == {"缺有效量价或因子": 2, "有公司行动待复核": 1}
    assert [len(s["items"]) for s in us["stories"]] == [9, 3]
    assert us["stories"][0]["items"][0]["window"][-1] == 163
    assert db.get(DiscoveryEdition, ("A股", WEEK)).content["reason"]
    db.query(InstrumentDailyBar).delete()
    assert publish_weekly(db, now=NOW) == 0
    db.commit()
    assert db.get(DiscoveryEdition, ("US", WEEK)).content == us


def test_archive_is_authenticated_and_never_generates():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from app.core.database import Base

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db_session:
        check_archive(db_session)


def check_archive(db_session):
    app = FastAPI()
    app.include_router(router, prefix="/discovery-editions")
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)
    assert client.get("/discovery-editions").status_code in (401, 403)
    assert client.get("/discovery-editions/preview").status_code in (401, 403)
    app.dependency_overrides[get_current_user] = lambda: True
    assert client.get("/discovery-editions?market=US").json()["edition"] is None
    assert client.get("/discovery-editions?market=HK").status_code == 422
    assert db_session.query(DiscoveryEdition).count() == 0
    publish_weekly(db_session, now=NOW)
    page = client.get("/discovery-editions?market=US")
    assert page.headers["Cache-Control"] == "private, no-store"
    assert page.json()["edition"]["dates"][-1] == "2026-12-24"
    assert client.get("/discovery-editions?market=US&week=2026-01-01").json()["edition"] is None


def test_notebook_shows_findings_only_when_anchored():
    from types import SimpleNamespace

    from app.api.v1.discovery_editions import _notebook

    desk = {
        "name": "文化",
        "state": "pass",
        "question": "复购？",
        "finding": "需看票房",
        "quote": "原题未见",
        "items": [{"id": 9, "title": "这里有演出线索"}],
    }
    issue = SimpleNamespace(cutoff=WEEK, payload={"desks": {"culture": desk}})
    assert "finding" not in _notebook(issue)
    desk["quote"] = "演出线索"
    assert _notebook(issue)["id"] == 9
    desk["state"] = "conflict"
    assert "finding" not in _notebook(issue)
