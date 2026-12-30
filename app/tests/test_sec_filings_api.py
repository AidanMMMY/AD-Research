"""Tests for the SEC filings API endpoints.

Covers:
- Listing endpoint: pagination + filters (ticker, form_type, date range).
- Coverage endpoint: aggregate stats.
- Detail endpoint: success + 404.
- Accession-based lookup: success + 404.
- Sync ticker endpoint: admin-only, calls provider.
- Refresh endpoint: admin-only.
- Auth: every endpoint requires a logged-in user.
"""

from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import deps as api_deps
from app.api.v1 import sec_filings as sec_filings_module
from app.main import app
from app.models.etf import ETFInfo
from app.models.sec_filing import SecFiling
from app.services.sec_filing_service import SecFilingService

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def db_session():
    """Yield a fresh in-memory SQLite session backed by a clean schema.

    Only creates the tables this test file touches (``sec_filings``)
    so we sidestep pre-existing duplicate-index issues in unrelated
    tables that share ``Base.metadata``.
    """
    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    from app.models.sec_filing import SecFiling as _SecFiling

    _SecFiling.__table__.create(engine, checkfirst=True)
    ETFInfo.__table__.create(engine, checkfirst=True)
    Session_ = sessionmaker(bind=engine)
    session = Session_()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _override_user(role: str = "user"):
    from app.schemas.auth import UserResponse

    def _dep():
        return UserResponse(id=1, username="tester", role=role)

    return _dep


def _seed_filings(db, rows):
    for r in rows:
        db.add(SecFiling(**r))
    db.commit()


def _filing_row(
    ticker: str = "AAPL",
    cik: str = "0000320193",
    form_type: str = "10-K",
    filing_date: date = date(2026, 1, 15),
    accession: str | None = None,
    extraction_status: str = "pending",
):
    return {
        "cik": cik,
        "ticker": ticker,
        "company_name": f"{ticker} Inc",
        "form_type": form_type,
        "filing_date": filing_date,
        "report_period": filing_date,
        "accession_number": accession or f"0000{cik}-26-{abs(hash(ticker+form_type)) % 1000000:06d}",
        "primary_document": "form.htm",
        "filing_url": "https://www.sec.gov/cgi-bin/browse-edgar",
        "extraction_status": extraction_status,
        "source": "sec_edgar",
    }


@pytest.fixture
def client(db_session):
    def _get_db_override():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[api_deps.get_db] = _get_db_override
    app.dependency_overrides[sec_filings_module.get_current_user] = _override_user(role="user")

    with TestClient(app) as c:
        try:
            yield c
        finally:
            app.dependency_overrides.clear()


@pytest.fixture
def admin_client(db_session):
    def _get_db_override():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[api_deps.get_db] = _get_db_override
    app.dependency_overrides[sec_filings_module.get_current_user] = _override_user(role="admin")

    with TestClient(app) as c:
        try:
            yield c
        finally:
            app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_list_filings_empty(client):
    resp = client.get("/api/v1/sec-filings")
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["total"] == 0


def test_list_filings_with_data(client, db_session):
    _seed_filings(
        db_session,
        [
            _filing_row(ticker="AAPL", accession="0000320193-26-000001"),
            _filing_row(ticker="AAPL", form_type="10-Q",
                        accession="0000320193-26-000002",
                        filing_date=date(2026, 4, 15)),
            _filing_row(ticker="MSFT", accession="0000789019-26-000001"),
        ],
    )
    resp = client.get("/api/v1/sec-filings?ticker=AAPL")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert all(item["ticker"] == "AAPL" for item in body["items"])


def test_list_filings_filter_form_type(client, db_session):
    _seed_filings(
        db_session,
        [
            _filing_row(form_type="10-K", accession="0000320193-26-000010"),
            _filing_row(form_type="10-Q", accession="0000320193-26-000011"),
        ],
    )
    resp = client.get("/api/v1/sec-filings?form_type=10-K")
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["form_type"] == "10-K"


def test_list_filings_date_range(client, db_session):
    _seed_filings(
        db_session,
        [
            _filing_row(filing_date=date(2025, 6, 1), accession="0000320193-26-000020"),
            _filing_row(filing_date=date(2026, 6, 1), accession="0000320193-26-000021"),
        ],
    )
    resp = client.get("/api/v1/sec-filings?start_date=2026-01-01&end_date=2026-12-31")
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["filing_date"] == "2026-06-01"


def test_coverage_endpoint(client, db_session):
    _seed_filings(
        db_session,
        [
            _filing_row(form_type="10-K", accession="0000320193-26-000030",
                        extraction_status="success"),
            _filing_row(ticker="MSFT", accession="0000789019-26-000030",
                        extraction_status="pending"),
        ],
    )
    resp = client.get("/api/v1/sec-filings/coverage")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_filings"] == 2
    assert body["tracked_tickers"] == 2
    # A success flag without any facts is not usable coverage.
    assert body["extractions_completed"] == 0
    assert body["extractions_pending"] == 2
    assert "10-K" in body["by_form_type"]


def test_filing_detail_success(client, db_session):
    _seed_filings(db_session, [_filing_row(accession="0000320193-26-000040")])
    resp = client.get("/api/v1/sec-filings/1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["accession_number"] == "0000320193-26-000040"


def test_filing_detail_not_found(client):
    resp = client.get("/api/v1/sec-filings/999")
    assert resp.status_code == 404


def test_filing_by_accession(client, db_session):
    _seed_filings(db_session, [_filing_row(accession="0000320193-26-000050")])
    resp = client.get("/api/v1/sec-filings/by-accession/0000320193-26-000050")
    assert resp.status_code == 200
    body = resp.json()
    assert body["accession_number"] == "0000320193-26-000050"


def test_filing_by_accession_not_found(client):
    resp = client.get("/api/v1/sec-filings/by-accession/nonexistent")
    assert resp.status_code == 404


def test_sync_ticker_requires_admin(client):
    """Sync endpoint requires admin role."""
    resp = client.post("/api/v1/sec-filings/sync/AAPL")
    assert resp.status_code == 403


def test_sync_ticker_admin_success(admin_client, db_session):
    """Admin sync calls the provider and returns ok."""
    mock_provider = MagicMock()
    mock_provider.load_ticker_to_cik_map.return_value = {"AAPL": "0000320193"}
    mock_provider.fetch_submissions.return_value = {
        "name": "Apple Inc.",
        "filings": {
            "recent": {
                "form": ["10-K", "10-Q"],
                "filingDate": ["2026-01-15", "2026-04-15"],
                "reportDate": ["2025-12-31", "2026-03-31"],
                "accessionNumber": ["0000320193-26-000100", "0000320193-26-000101"],
                "primaryDocument": ["form10k.htm", "form10q.htm"],
            }
        },
    }

    with patch.object(SecFilingService, "__init__", lambda self, db, provider=None: setattr(self, "db", db) or setattr(self, "provider", mock_provider)):
        # Patch the provider class so service picks up our mock
        with patch("app.services.sec_filing_service.SecEdgarProvider", return_value=mock_provider):
            resp = admin_client.post("/api/v1/sec-filings/sync/AAPL")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["status"] == "ok"
            assert body["ticker"] == "AAPL"
            assert body["written"] == 2


def test_refresh_requires_admin(client):
    resp = client.post("/api/v1/sec-filings/refresh")
    assert resp.status_code == 403


def test_refresh_admin_success(admin_client):
    mock_pipeline = MagicMock()
    mock_result = MagicMock()
    mock_result.success = True
    mock_result.records = 5
    mock_result.warnings = []
    mock_pipeline.run_with_retry.return_value = mock_result

    with patch("app.api.v1.sec_filings.SecEdgarPipeline", return_value=mock_pipeline):
        with patch("app.api.v1.sec_filings.SessionLocal") as mock_session_local:
            mock_session_local.return_value = MagicMock()
            resp = admin_client.post("/api/v1/sec-filings/refresh")
            assert resp.status_code == 202, resp.text
            assert resp.json()["status"] == "ok"


def test_extract_metrics_requires_admin(client, db_session):
    _seed_filings(db_session, [_filing_row(accession="0000320193-26-000200")])
    resp = client.post("/api/v1/sec-filings/1/extract-metrics")
    assert resp.status_code == 403


def test_extract_metrics_admin_success(admin_client, db_session):
    _seed_filings(db_session, [_filing_row(accession="0000320193-26-000210")])
    mock_provider = MagicMock()
    mock_provider.fetch_company_facts.return_value = {"cik":320193, "facts": {}}
    mock_provider.extract_metrics.return_value = [{"concept":"Revenues","value":100,"unit":"USD","accession":"0000320193-26-000210","period_end":"2026-01-15","filed":"2026-01-15","form":"10-K"}]

    with patch("app.api.v1.sec_filings.get_db", return_value=iter([db_session])):
        with patch.object(SecFilingService, "__init__", lambda self, db, provider=None: setattr(self, "db", db) or setattr(self, "provider", mock_provider)):
            with patch("app.services.sec_filing_service.SecEdgarProvider", return_value=mock_provider):
                resp = admin_client.post("/api/v1/sec-filings/1/extract-metrics")
                assert resp.status_code == 200
                assert resp.json()["status"] == "ok"


def test_unauthenticated_request_rejected():
    """No auth override → 401 / 403."""
    with TestClient(app) as c:
        resp = c.get("/api/v1/sec-filings")
        assert resp.status_code in (401, 403)


def test_extraction_filter_counts_beyond_current_page(client, db_session):
    records = [
        _filing_row(accession=f"0000320193-26-{i:06d}", extraction_status="pending")
        for i in range(1, 25)
    ]
    records[0].update(extraction_status="success", extracted_metrics=[{"concept": "Assets", "value": 4}])
    records[1].update(extraction_status="success", extracted_metrics=[])
    records[2].update(extraction_status="failed")
    records.append(_filing_row(ticker="OTHER", accession="0000320193-26-000070"))
    _seed_filings(db_session, records)
    url = "/api/v1/sec-filings?ticker=AAPL.US&page_size=2"
    result = client.get(url + "&extraction_status=success").json()
    assert result["status_counts"] == {"pending": 22, "success": 1, "failed": 1, "all": 24}
    assert result["total"] == 1
    assert result["items"][0]["filing_url"].endswith("/320193/0000320193-26-000001-index.html")
    pending = client.get(url + "&extraction_status=pending&page=11").json()
    assert pending["total"] == 22
    assert pending["items"][-1]["accession_number"] == "0000320193-26-000002"
    assert pending["items"][-1]["extraction_status"] == "pending"
    assert client.get(url + "&extraction_status=bad").status_code == 422


def test_manual_sec_jobs_do_not_compete_with_weekly_collection(admin_client, db_session):
    from contextlib import nullcontext

    _seed_filings(db_session, [_filing_row(accession="0000320193-26-000100")])
    with patch("app.api.v1.sec_filings.redis_lock", side_effect=lambda *a, **kw: nullcontext(False)) as lock:
        for suffix in ("refresh", "sync/AAPL", "1/extract-metrics"):
            assert admin_client.post("/api/v1/sec-filings/" + suffix).status_code == 409
            assert lock.call_args.args[0] == "sec_edgar_daily"


def test_sec_read_evidence_scopes_related_forms_and_fact_context(client, db_session):
    from app.tests.test_data.test_sec_evidence import AMENDMENT, CIK, ID, filing

    original = filing()
    revision = filing(AMENDMENT, "10-K/A")
    later = filing("0000320193-24-000125", "10-K/A")
    later.filing_date = date(2024, 12, 1)
    unrelated = [filing(f"0000320193-24-00013{i}", "10-K/A") for i in range(4)]
    unrelated[0].cik = "0000320194"
    unrelated[1].report_period = None
    unrelated[2].report_period = date(2023, 9, 28)
    unrelated[3].form_type = "10-Q/A"
    db_session.add_all([original, revision, later, *unrelated])
    db_session.commit()
    common = {
        "accession": ID, "period_end": "2024-09-28", "filed": "2024-11-01", "form": "10-K",
        "unit": "USD", "namespace": "us-gaap", "concept": "Assets", "value": 9007199254740993,
    }
    sales = dict(common, concept="Revenues", period_start="2023-10-01", value=0)
    assert SecFilingService(db_session).save_verified_metrics(original, CIK, [
        common, sales, dict(sales, period_start="2024-07-01", value=-10),
    ])
    base = "/api/v1/sec-filings/"
    detail = client.get(base + str(original.id)).json()
    assert detail == client.get(base + "by-accession/" + ID).json()
    assert [r["id"] for r in detail["related_filings"]] == [revision.id, later.id]
    assert [r["value"] for r in detail["evidence"]] == ["9007199254740993", "0", "-10"]
    assert [r["period_start"] for r in detail["evidence"]] == [None, "2023-10-01", "2024-07-01"]
    assert all("extracted_metrics" not in row for row in detail["related_filings"])
    amended = client.get(base + str(revision.id)).json()
    assert not amended["evidence"]
    assert {r["id"] for r in amended["related_filings"]} == {original.id, later.id}
    assert client.get(base + str(unrelated[1].id)).json()["related_filings"] == []
    assert "related_filings" not in client.get(base[:-1]).json()["items"][0]


def test_sec_read_quarantines_unverifiable_and_conflicting_values(client, db_session):
    from app.tests.test_data.test_sec_evidence import ID, filing

    row = filing()
    row.extraction_status = "success"
    fact = {
        "cik": row.cik, "accession": ID, "period_end": "2024-09-28", "filed": "2024-11-01", "form": "10-K",
        "unit": "USD", "namespace": "us-gaap", "concept": "Assets", "value": 301,
    }
    row.extracted_metrics = [
        fact, dict(fact, value=302), dict(fact, unit="EUR"), dict(fact, unit="EUR"),
        dict(fact, unit="shares"), dict(fact, concept="Revenues"),
        dict(fact, concept="Revenues", period_start="2024-09-29"),
        dict(fact, concept="Revenues", period_start="2024-01-32"),
        dict(fact, namespace="unknown"), dict(fact, accession="other"), dict(fact, value=False),
        dict(fact, concept="Liabilities", period_start="2024-01-01"),
        dict(fact, concept="Liabilities", filed="2020-01-01"),
        dict(fact, concept="Liabilities", form="10-Q"),
        dict(fact, concept="Liabilities", period_end="2023-09-28"),
        dict(fact, concept="Liabilities", cik="0000000009"),
        dict(fact, concept="Liabilities", cik=None),
    ]
    db_session.add(row)
    db_session.commit()
    data = client.get(f"/api/v1/sec-filings/{row.id}").json()
    assert [(v["unit"], v["value"]) for v in data["evidence"]] == [("EUR", "301")]
    assert data["conflicting_contexts"] == 1
    assert data["excluded_observations"] == 13
    assert len(data["extracted_metrics"]) == 17


def test_sec_instrument_links_require_current_issuer_and_us_stock(client, db_session, monkeypatch, tmp_path):
    from app.data.providers import sec_edgar_provider as provider

    _seed_filings(db_session, [
        _filing_row(),
        _filing_row("BLK", "0001364742"),
        _filing_row("AMD", "0000002488"),
        _filing_row("MSFT", "0000789019"),
    ])
    db_session.add_all([
        ETFInfo(code="AAPL.US", name="Apple", market="US", instrument_type="STOCK"),
        ETFInfo(code="BLK.US", name="BlackRock", market="US", instrument_type="STOCK"),
        ETFInfo(code="AMD.US", name="wrong type", market="US", instrument_type="ETF"),
    ])
    db_session.commit()

    def links():
        return {
            item["ticker"]: item["instrument_code"]
            for item in client.get("/api/v1/sec-filings").json()["items"]
        }

    request = MagicMock(side_effect=AssertionError("navigation must not refresh SEC"))
    monkeypatch.setattr(provider.SecEdgarProvider, "load_ticker_to_cik_map", request)
    assert links() == {"AAPL": "AAPL.US", "BLK": None, "AMD": None, "MSFT": None}
    monkeypatch.setattr(provider, "_TICKER_CACHE_PATH", tmp_path / "missing")
    assert not any(links().values())
    request.assert_not_called()


def test_mismapped_issuer_is_quarantined_without_changing_raw_rows(client, db_session):
    from app.data.pipelines.sec_edgar import SecEdgarPipeline
    from app.data.providers.sec_edgar_provider import SecEdgarProvider

    mapping = SecEdgarProvider.cached_tickers()
    assert [mapping[k] for k in ("PEP", "LOW", "TXN")] == [
        "0000077476", "0000060667", "0000097476",
    ]
    bad = "0000077360-26-999999"
    good = "0000077476-26-999999"
    _seed_filings(db_session, [
        _filing_row("PEP", "0000077360", accession=bad),
        _filing_row("PEP", "0000077476", accession=good, extraction_status="failed"),
    ])
    base = "/api/v1/sec-filings"
    old = db_session.query(SecFiling).filter_by(accession_number=bad).one()
    assert client.get(f"{base}/{old.id}").status_code == 404
    assert client.get(f"{base}/by-accession/{bad}").status_code == 404
    assert client.get(f"{base}/by-accession/{good}").status_code == 200
    page = client.get(base, params={"ticker": "PEP"}).json()
    assert page["total"] == 1 and page["items"][0]["cik"] == "0000077476"
    assert client.get(base + "/coverage").json()["total_filings"] == 1
    provider = MagicMock()
    service = SecFilingService(db_session, provider)
    assert not service.extract_metrics_for_filing(bad)
    provider.fetch_company_facts.assert_not_called()
    assert not service.save_verified_metrics(old, old.cik, [])
    pipeline = SecEdgarPipeline(db_session)
    pipeline.service = service
    assert pipeline._extract_pending() == 0
    provider.fetch_company_facts.assert_not_called()
    assert db_session.query(SecFiling).count() == 2


def test_submissions_check_registrant_and_actual_listed_symbols(db_session):
    provider = MagicMock()
    service = SecFilingService(db_session, provider)
    with pytest.raises(ValueError, match="rejected issuer"):
        service._sync_issuer("PEP", "0000077360")
    provider.fetch_submissions.assert_not_called()
    provider.fetch_submissions.return_value = {
        "cik": "0000077360", "tickers": ["PNR"], "filings": {"recent": {"form": []}}
    }
    with pytest.raises(ValueError, match="ticker mismatch"):
        service._sync_issuer("OTHER", "0000077360")
    provider.fetch_submissions.return_value = {
        "cik": "0001067983", "tickers": ["BRK-A", "BRK-B"], "filings": {"recent": {"form": []}}
    }
    assert service._sync_issuer("BRK.B", "0001067983") == 0


def test_xom_new_parent_does_not_relabel_valid_historical_filing(client, db_session):
    from app.data.providers.sec_edgar_provider import SecEdgarProvider
    from app.services.atlas_depth import depth

    assert SecEdgarProvider.cached_tickers()["XOM"] == "0002115436"
    old = "0000034088-25-999999"
    _seed_filings(db_session, [
        _filing_row("XOM", "0000034088", accession=old, filing_date=date(2025, 10, 31)),
    ])
    assert depth(db_session, "XOM.US") == []
    page = client.get("/api/v1/sec-filings?ticker=XOM").json()
    assert page["total"] == 1
    assert page["items"][0]["cik"] == "0000034088"
    assert page["items"][0]["instrument_code"] is None
