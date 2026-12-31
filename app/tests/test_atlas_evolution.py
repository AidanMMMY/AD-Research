from datetime import datetime
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1 import company_atlas as api
from app.models.cninfo_report import CninfoReport
from app.models.etf import ETFInfo
from app.services import atlas_depth as atlas

CODE = "688200.SH"
URL = "/company-atlas/" + CODE


def filing(ann, title, day, created, **kwargs):
    attrs = {
        "ts_code": CODE,
        "stock_code": CODE[:6],
        "sec_code": CODE[:6],
        "announcement_id": ann,
        "source": "cninfo",
        "announcement_title": title,
        "is_periodic": True,
        "adjunct_type": "semi",
        "fiscal_year": 2025,
        "announcement_time": datetime.fromisoformat(day),
        "adjunct_url": f"finalpage/{day}/{ann}.PDF",
        "created_at": datetime.fromisoformat(created),
        "updated_at": datetime.fromisoformat(created),
    }
    return CninfoReport(**(attrs | kwargs))


@pytest.fixture
def setup(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for model in (ETFInfo, CninfoReport):
        model.__table__.create(engine)
    app = FastAPI()
    app.include_router(api.router, prefix="/company-atlas")

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 31, 14, tzinfo=atlas._CN).astimezone(tz)

    monkeypatch.setattr(atlas, "datetime", Clock)
    monkeypatch.setattr(api, "datetime", Clock)
    with Session(engine) as db, TestClient(app) as client:
        app.dependency_overrides[api.get_db] = lambda: db
        assert client.get(URL + "?timeline_at=2026-09-01").status_code in (401, 403)
        app.dependency_overrides[api.get_current_user] = lambda: {"role": "user"}
        db.add(ETFInfo(code=CODE, name="华峰测控", market="A股", instrument_type="STOCK"))
        db.flush()
        yield db, client
    engine.dispose()


def test_asof_late_listing_mutable_metadata_and_no_current_context(setup, monkeypatch):
    db, client = setup
    failing = Mock(side_effect=AssertionError("not historical"))
    monkeypatch.setattr(api, "profile", failing)
    monkeypatch.setattr(api, "signals", failing)
    monkeypatch.setattr(atlas, "_matches_pdf", failing)
    db.add(
        filing(
            "1225534170",
            "华峰测控2026年半年度报告",
            "2026-08-31",
            "2026-09-02T21:17:57",
            updated_at=datetime(2026, 9, 9),
            extracted_at=datetime(2026, 9, 12),
            extraction_status="extracted",
        )
    )
    db.flush()

    def get(day):
        r = client.get(URL + "?timeline_at=2026-09-" + day)
        assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
        response = r.json()
        assert response["depth"] == response["signals"] == [] and response["business"] is None
        return response["timeline"]["events"]

    assert get("01") == []
    (early,) = get("02")
    assert early["available_on"] == "2026-09-02" and early["published"] == "2026-08-31"
    assert early["edition"] == "unknown" and not any(
        early[k] for k in ("title", "url", "period", "extracted_at", "pages", "fact")
    )
    (known,) = get("10")
    assert known["period"] == "2026 半年报" and known["extracted_at"] is None
    assert get("12")[0]["extracted_at"].startswith("2026-09-12")
    assert client.get(URL + "?timeline_at=2099-01-01").status_code == 422
    assert client.get(URL + "?timeline_at=invalid").status_code == 422
    assert not failing.called


def test_one_metadata_read_period_evidence_and_competing_correction(setup, monkeypatch):
    db, client = setup
    monkeypatch.setattr(api, "profile", lambda *_: None)
    monkeypatch.setattr(api, "signals", lambda *_: [])
    monkeypatch.setattr(atlas, "_matches_pdf", lambda *_: True)
    db.add_all(
        [
            filing(
                "1225240548",
                "华峰测控2026年一季度报告",
                "2026-04-29",
                "2026-07-14",
                adjunct_type="q1",
                extraction_status="extracted",
                extracted_at=datetime(2026, 8, 25),
            ),
            filing(
                "1225240540",
                "华峰测控2025年度报告",
                "2026-04-29",
                "2026-07-14",
                adjunct_type="annual",
            ),
            filing("99", "华峰测控2026年半年度报告摘要", "2026-08-31", "2026-09-02"),
            filing("98", "华峰测控2026年半年度报告", "2026-08-31", "2026-09-02", sec_code="999999"),
            filing(
                "97", "华峰测控2026年半年度报告", "2026-08-31", "2026-09-02", source="eastmoney"
            ),
            filing("96", "华峰测控2024年半年度报告", "2024-08-31", "2026-09-02"),
        ]
    )
    db.flush()
    statements = []
    event.listen(
        db.get_bind(),
        "before_cursor_execute",
        lambda conn, cursor, stmt, *_: statements.append(stmt),
    )
    current = client.get(URL).json()
    queries = [s for s in statements if "FROM cninfo_reports" in s]
    assert (
        len(queries) == 1 and "extracted_text" not in queries[0] and "raw_payload" not in queries[0]
    )
    q1, annual = current["timeline"]["events"]
    assert q1["period"] == "2026 一季报" and "+74,155,710.76" in q1["fact"]
    assert q1["pages"][0]["url"].endswith("#page=8") and q1["pages"][1]["url"].endswith("#page=10")
    assert annual["pages"][0]["url"].endswith("#page=25")
    db.add(
        filing(
            "1234",
            "关于2026年一季度报告的更正公告",
            "2026-10-01",
            "2026-10-04",
            adjunct_type="other",
            is_periodic=False,
        )
    )
    db.flush()
    previous = client.get(URL + "?timeline_at=2026-10-03").json()["timeline"]["events"]
    assert len(previous) == 2 and not any(e["fact"] or e["pages"] for e in previous)
    revision, original, _ = client.get(URL).json()["timeline"]["events"]
    assert revision["edition"] == "revision" and not original["fact"] and not original["pages"]


def test_scope_dates_and_unsafe_url(setup):
    db, client = setup
    db.add_all(
        [
            filing(
                "988",
                "2026年半年度报告",
                "2026-08-31",
                "2026-08-29",
                adjunct_url="https://other.test/test",
            ),
            filing("989", "2026年半年度报告", "2026-08-31", "2026-09-01"),
        ]
    )
    db.flush()

    def history(day):
        return client.get(URL + "?timeline_at=2026-08-" + day).json()["timeline"]["events"]

    assert history("30") == []
    (item,) = history("31")
    assert item["available_on"] == "2026-08-31" and not item["url"]
    db.get(ETFInfo, CODE).status = "delisted"
    db.flush()
    assert client.get(URL + "?timeline_at=2026-08-31").status_code == 404
