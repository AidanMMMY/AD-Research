import hashlib
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1.cninfo_reports import get_current_user, get_db, router
from app.models.cninfo_report import CninfoReport
from app.services import filing_peers
from app.services import liquor_updates as updates

DAY = datetime(2026, 12, 31, 10, tzinfo=updates.CN)
CODE = "600779.SH"
SAMPLE = updates.Q1[CODE]


def seed(db, **overrides):
    values = {
        "ts_code": CODE,
        "sec_code": "600779",
        "stock_code": "600779",
        "announcement_id": SAMPLE["announcement"],
        "announcement_title": "水井坊2026年第一季度报告",
        "announcement_time": datetime(2026, 4, 30, 8, tzinfo=updates.CN),
        "created_at": datetime(2026, 7, 12, 7, tzinfo=updates.CN),
        "extracted_at": datetime(2026, 8, 23, 4, tzinfo=updates.CN),
        "adjunct_url": "finalpage/2026-04-30/1225259501.PDF",
        "adjunct_type": "q1",
        "fiscal_year": 2025,
        "source": "cninfo",
        "is_periodic": True,
        "extraction_status": "extracted",
        "extracted_text": "sensitive body",
        "raw_payload": "sensitive payload",
    }
    row = CninfoReport(**(values | overrides))
    db.add(row)
    db.flush()
    return row


def company(db):
    return updates._company(
        db, {"symbol": CODE, "name": "水井坊", "announcement": "1225259544"}, DAY
    )


@pytest.fixture
def original(db_session, tmp_path, monkeypatch):
    path = tmp_path / "test.pdf"
    body = b"%PDF-1.5\nISOLATED\n%%EOF"
    path.write_bytes(body)
    monkeypatch.setattr(filing_peers, "_DEFAULT_PDF_DIR", tmp_path)
    monkeypatch.setitem(SAMPLE, "size", len(body))
    monkeypatch.setitem(SAMPLE, "sha256", hashlib.sha256(body).hexdigest())
    seed(db_session, file_path=str(path))
    return path


def test_q1_is_context_not_later_and_requires_hash_and_columns(db_session, original, monkeypatch):
    row = company(db_session)
    assert not row["limited"] and not row["records"]
    assert row["baseline"]["cells"]["receipts"]["page"] == 11
    assert row["baseline"]["cells"]["net"]["delta"] == "645893936.55"
    with monkeypatch.context() as patch:
        patch.setitem(SAMPLE["cells"]["net"], "delta", "0")
        assert not company(db_session)["baseline"]
    original.write_bytes(original.read_bytes().replace(b"ISOLATED", b"MUTATION"))
    assert not company(db_session)["baseline"]


@pytest.mark.parametrize(
    "changes",
    [
        {"sec_code": "603589"},
        {"announcement_title": "其他公司2026年一季度报告"},
        {"adjunct_url": "finalpage/2026-04-30/1225259509.PDF"},
        {"source": "mirror"},
        {"extracted_at": DAY},
        {"created_at": DAY},
        {"is_periodic": False},
    ],
)
def test_mismatched_source_unavailable_for_baseline(db_session, original, changes):
    row = db_session.query(CninfoReport).one()
    for key, value in changes.items():
        setattr(row, key, value)
    db_session.flush()
    assert not company(db_session)["baseline"]


def test_future_rows_revisions_reprints_and_late_inventory(db_session, original):
    seed(db_session, announcement_id="1000000001", announcement_time=DAY + timedelta(hours=1))
    seed(db_session, announcement_id="1000000002", created_at=DAY + timedelta(hours=1))
    seed(
        db_session,
        announcement_id="1000000003",
        announcement_title="水井坊2026年半年度报告摘要",
        adjunct_type="semi",
    )
    assert company(db_session)["baseline"]
    assert not company(db_session)["records"]
    seed(
        db_session,
        announcement_id="1000000004",
        announcement_title="水井坊2026年半年度报告",
        adjunct_type="semi",
        created_at=DAY,
        announcement_time=datetime(2026, 8, 29, 8, tzinfo=updates.CN),
        extracted_at=None,
    )
    seed(
        db_session,
        announcement_id="1000000005",
        announcement_title="水井坊2026年第一季度报告（更正版）",
        announcement_time=DAY,
        created_at=DAY,
    )
    res = company(db_session)
    assert not res["baseline"]
    first, second = res["records"]
    assert first["revision"] and first["later"]
    assert not second["later"] and second["late_entry"] and not second["extracted"]
    assert second["url"] is None
    seed(
        db_session,
        announcement_id="1000000006",
        announcement_title="水井坊2026年半年度报告",
        adjunct_type="semi",
        announcement_time=DAY,
        created_at=DAY,
    )
    assert sum(r["repeated"] for r in company(db_session)["records"]) == 2


def test_bound_and_scope_isolation(db_session, original):
    for n in range(25):
        seed(
            db_session,
            announcement_id=str(1111111120 + n),
            announcement_title="水井坊2026年半年度报告",
            adjunct_type="semi",
        )
    result = company(db_session)
    assert result["limited"] and not result["baseline"] and len(result["records"]) <= 24


def test_authenticated_scoped_route_has_no_private_content():
    db_engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    CninfoReport.__table__.create(db_engine)
    app = FastAPI()
    app.include_router(router, prefix="/cninfo-reports")
    path = "/cninfo-reports/peers/liquor-updates"
    with Session(db_engine) as db, TestClient(app) as client:
        seed(db)
        app.dependency_overrides[get_db] = lambda: db
        assert client.get(path).status_code in (401, 403)
        app.dependency_overrides[get_current_user] = lambda: object()
        response = client.get(path)
        assert response.status_code == 200
        assert {c["symbol"] for c in response.json()["companies"]} == set(updates.Q1)
        assert "sensitive" not in response.text
        assert "file_path" not in response.text
        assert not db.new and not db.dirty
    db_engine.dispose()
