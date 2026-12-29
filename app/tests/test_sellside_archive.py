from datetime import date, datetime
from hashlib import sha256
from types import SimpleNamespace

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1 import research_reports as api
from app.core.database import Base
from app.data.providers import sellside_directory as directory
from app.models.research_report import ResearchReport, ResearchReportCopy
from app.models.user import User
from app.schemas.auth import UserResponse
from app.services.research_report_service import ResearchReportService
from app.services.sellside_archive import Permit, import_copy, revoke


def sample():
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 80), "600001 / BrokerTest / Quarterly Review / 2026-12-26")
        pdf.new_page()
        pdf.new_page().insert_text((50, 80), "Page three - personal test only")
        return pdf.tobytes()


@pytest.fixture
def workspace():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(User(username="reader", password_hash="no-login", id=1))
        db.add(
            ResearchReport(
                id=11,
                ts_code="600001.SH",
                name="test",
                title="Quarterly Review",
                org_name="BrokerTest",
                publish_date=date(2026, 12, 26),
            )
        )
        db.commit()
        pdf = sample()
        permit = Permit(
            report_id=11,
            owner_id=1,
            sha256=sha256(pdf).hexdigest(),
            source_ref="broker.test.1",
            license_ref="internal-1",
            version="v1",
            publish_date="2026-12-26",
            permanent_private_storage=True,
        )
        yield db, pdf, permit
    engine.dispose()


def test_private_page_and_file_require_correct_owner_and_current_permission(workspace):
    db, pdf, permit = workspace
    assert import_copy(db, permit, pdf) == {"state": "dry_run", "page_count": 3, "blank_count": 1}
    assert db.query(ResearchReportCopy).count() == 0
    assert import_copy(db, permit, pdf, apply=True)["state"] == "stored"
    assert import_copy(db, permit, pdf, apply=True)["state"] == "existing"
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/research-reports")
    app.dependency_overrides[api.get_research_report_service] = lambda: ResearchReportService(db)
    path = "/api/v1/research-reports/11/private-copy"
    file = path + "/1/file"
    with TestClient(app) as client:
        search = path + "/1/search"
        term = {"query": "Personal TEST"}
        assert client.post(search, json=term).status_code in {401, 403}
        assert client.get(path).status_code in {401, 403}
        app.dependency_overrides[api.get_current_user] = lambda: UserResponse(
            id=2, username="other", role="admin"
        )
        assert client.get(path).status_code == 404
        assert client.get(file).status_code == 404
        assert client.post(search, json=term).status_code == 404
        app.dependency_overrides[api.get_current_user] = lambda: UserResponse(
            id=1, username="reader", role="user"
        )
        response = client.get(path, params={"page": 3})
        assert response.status_code == 200
        assert "personal test" in response.json()["content"]
        assert "no-store" in response.headers["cache-control"]
        assert "license_ref" not in response.text
        assert client.get(path, params={"page": 2}).json()["content"] == ""
        assert client.get(path, params={"page": 4}).status_code == 404
        assert client.get(path, params={"copy_id": 2}).status_code == 404
        hits = client.post(search, json=term)
        assert 3 in hits.json()["pages"] and 2 not in hits.json()["pages"]
        assert set(hits.json()) == {"pages"} and "no-store" in hits.headers["cache-control"]
        assert client.post(search, json={"query": "  "}).status_code == 422
        assert client.get(file).content == pdf
        owned = db.get(ResearchReportCopy, 1)
        owned.file_bytes = b"corrupt"
        db.commit()
        assert client.get(file).status_code == 409
        assert revoke(db, permit)["state"] == "dry_run"
        assert revoke(db, permit, apply=True)["state"] == "revoked"
        assert import_copy(db, permit, pdf, apply=True)["state"] == "revoked"
        assert client.get(path).status_code == client.get(file).status_code == 404


def test_mismatched_document_and_missing_grant_withhold_bytes(workspace):
    db, pdf, permit = workspace
    with pytest.raises(ValueError, match="authorization"):
        import_copy(db, permit.model_copy(update={"permanent_private_storage": False}), pdf)
    with pytest.raises(ValueError, match="digest"):
        import_copy(db, permit, pdf + b"invalid")
    db.get(ResearchReport, 11).org_name = "another firm"
    with pytest.raises(ValueError, match="institution"):
        import_copy(db, permit, pdf, apply=True)
    assert db.query(ResearchReportCopy).count() == 0


def test_optional_directory_deduplicates_forecast_years_preserves_conflicts(
    db_session, monkeypatch
):
    monkeypatch.delenv("SELLSIDE_TUSHARE_RC", raising=False)
    assert directory.supplement(db_session) == {"status": "disabled"}
    monkeypatch.setenv("SELLSIDE_TUSHARE_RC", "authorized")
    clock = SimpleNamespace(now=lambda zone: datetime(2026, 12, 28, 8, 0, tzinfo=zone))
    monkeypatch.setattr(directory, "datetime", clock)
    assert directory.supplement(db_session) == {"status": "not_due"}
    clock.now = lambda zone: datetime(2026, 12, 28, 18, 0, tzinfo=zone)
    monkeypatch.setattr(directory, "get_settings", lambda: SimpleNamespace(tushare_token="mock"))
    claims = iter([True, False])
    monkeypatch.setattr(
        directory,
        "get_redis_client",
        lambda: SimpleNamespace(set=lambda *args, **kwargs: next(claims)),
    )

    def fetch(day, token):
        row = ["600001.SH", "BrokerTest", day.strftime("%Y%m%d"), "Title", "Firm", "Rating"]
        return {
            "fields": list(directory.FIELDS),
            "items": [
                row,
                row,
                [*row[:3], "Another", "Firm", "Buy"],
                [*row[:3], "Another", "Other", "Buy"],
                [*row[:2], "20150301", *row[3:]],
            ],
        }

    monkeypatch.setattr(directory, "_fetch", fetch)
    result = directory.supplement(db_session)
    assert result["inserted"] == result["ambiguous"] == result["excluded"] == 1
    assert directory.supplement(db_session)["status"] == "already_attempted"
    report = db_session.query(ResearchReport).one()
    assert report.source == directory.SOURCE and not report.pdf_url
    svc = ResearchReportService(db_session)
    assert (
        svc._upsert(
            [
                {
                    "ts_code": report.ts_code,
                    "name": "X",
                    "title": report.title,
                    "publish_date": report.publish_date,
                    "org_name": "Other",
                }
            ]
        )
        == 0
    )
    assert report.org_name == "Firm" and svc.conflict_count == 1
    pdf = "https://example.org/report.pdf"
    matching = {
        "ts_code": report.ts_code,
        "name": report.name,
        "title": report.title,
        "publish_date": report.publish_date,
        "org_name": report.org_name,
        "rating": report.rating,
        "pdf_url": pdf,
    }
    assert svc._upsert([matching]) == 1
    assert report.source == directory.SOURCE and report.pdf_url == pdf
    assert svc._upsert([{**matching, "pdf_url": "https://example.org/other.pdf"}]) == 0
    assert report.pdf_url == pdf


def test_migration_keeps_populated_copies():
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    from sqlalchemy import inspect, text

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = (
        Path(__file__).resolve().parents[2]
        / "alembic/versions/d28ed1800001_sellside_private_copy.py"
    )
    spec = spec_from_file_location("archive_migration", path)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with create_engine("sqlite://").begin() as conn:
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        migration.downgrade()
        assert not inspect(conn).has_table("research_report_copies")
        migration.upgrade()
        conn.execute(
            text(
                "INSERT INTO research_report_copies (owner_id,report_id,sha256,source_ref,license_ref,"
                "version,extractor,file_bytes,pages,page_count,blank_count) "
                "VALUES (1,11,'abc','x','z','v1','test',x'00','[]',1,1)"
            )
        )
        with pytest.raises(RuntimeError, match="Private copies exist"):
            migration.downgrade()
        assert conn.scalar(text("SELECT count(*) FROM research_report_copies")) == 1
