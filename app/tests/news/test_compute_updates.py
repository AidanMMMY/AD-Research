"""Disjoint dates, publisher roles and sources for the compute research trial."""

import hashlib
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.api.deps import get_current_user, get_db
from app.api.v1 import ai_chain as api
from app.models.sec_filing import SecFiling
from app.services.news import compute_updates as service
from app.services.news._model_loader import NewsArticle

NOW = datetime(2026, 12, 31, 6, 51, tzinfo=UTC)
EARLY = "2026-11-07"
LATE = "2026-12-05"


def _news(idx, title, **fields):
    return NewsArticle(
        id=idx,
        source=fields.pop("source", "yahoo_finance"),
        url=fields.pop("url", "https://example.org/ignore"),
        title=title,
        source_id=str(idx),
        url_hash=str(idx),
        published_at=fields.pop("published_at", datetime(2026, 12, 30, 19, 6, 43)),
        fetched_at=fields.pop("fetched_at", datetime(2026, 12, 30, 19, 30)),
        **fields,
    )


def _filing(i, **fields):
    return SecFiling(
        cik=fields.pop("cik", "0000783325"),
        company_name=fields.pop("company_name", "WEC Energy Group, Inc."),
        ticker=fields.pop("ticker", "WEC"),
        filing_date=fields.pop("filing_date", date(2026, 12, 14)),
        form_type=fields.pop("form_type", "10-Q"),
        accession_number=fields.pop("accession_number", f"0000783325-26-{i:06}"),
        filing_url="https://example.org/ignore",
        created_at=fields.pop("created_at", NOW - timedelta(days=4)),
        updated_at=fields.pop("updated_at", NOW - timedelta(days=4)),
        **fields,
    )


def test_replay_two_baselines_and_unpublished_exhibit(db_session):
    before = datetime(2026, 12, 4, 20, tzinfo=UTC)
    assert not service.compute_updates(db_session, EARLY, before)["items"]
    [row] = service.compute_updates(db_session, EARLY, NOW)["items"]
    assert row["symbol"] == "WEC.US" and row["version"] == "0000783325-26-000117"
    assert "第 13 页" in row["basis"] and "未证明获批" in row["detail"]
    assert service.compute_updates(db_session, LATE, NOW)["items"] == []
    with pytest.raises(ValueError):
        service.compute_updates(db_session, "2020-01-01", NOW)


def test_exact_version_of_later_reporting_required(db_session, monkeypatch):
    content = "Replay fixture. Not an order."
    monkeypatch.setattr(service, "_TER_TEXT", hashlib.sha256(content.encode()).hexdigest())
    news = _news(
        service._TER_ARTICLE,
        "Teradyne Is Down 55% From Its June High. A question",
        url="https://www.tikr.com/blog/teradyne-is-down-53-from-its-june-high-what-will-it-take-to-get-back-to-480?ref=example",
        full_content=content,
        ai_cleanup_status="cleaned",
        full_content_fetched_at=datetime(2026, 12, 30, 19, 44),
    )
    db_session.add(news)
    db_session.flush()
    assert not service.compute_updates(
        db_session, LATE, datetime(2026, 12, 30, 19, 43, tzinfo=UTC)
    )["items"]
    [row] = service.compute_updates(db_session, LATE, NOW)["items"]
    assert row["kind"] == "secondary" and row["date"] == "2026-12-31"
    assert "不能证明" in row["detail"] and row["url"] == "/news/9676718"
    for attr, replacement in (
        ("source", "different"),
        ("url", "https://example.org/"),
        ("full_content", "changed"),
        ("ai_cleanup_status", "failed"),
        ("duplicate_of", 10),
        ("fetched_at", datetime(2027, 1, 1)),
    ):
        original = getattr(news, attr)
        setattr(news, attr, replacement)
        db_session.flush()
        assert not service.compute_updates(db_session, LATE, NOW)["items"]
        setattr(news, attr, original)


def test_sec_boundaries_revision_and_accession_dedup(db_session):
    db_session.add_all(
        [
            _filing(1, company_name="Another electric company"),
            _filing(2, cik="0000097210"),
            _filing(3, ticker="TXN"),
            _filing(4, filing_date=date(2026, 12, 5)),
            _filing(5, created_at=NOW + timedelta(minutes=1)),
            _filing(6, updated_at=NOW + timedelta(minutes=1)),
            _filing(7, accession_number="../../unsafe"),
            _filing(8, filing_date=NOW.date()),
            _filing(9, form_type="10-Q/A"),
            _filing(117, form_type="8-K", filing_date=date(2026, 12, 4)),
        ]
    )
    db_session.flush()
    [row] = service.compute_updates(db_session, LATE, NOW)["items"]
    assert "修订" in row["title"] and row["kind"] == "filing"
    assert (
        row["url"]
        == "https://www.sec.gov/Archives/edgar/data/783325/0000783325-26-000009-index.html"
    )
    assert (
        len(
            [
                r
                for r in service.compute_updates(db_session, EARLY, NOW)["items"]
                if r["version"] == service._WEC_VERSION
            ]
        )
        == 1
    )


def test_candidates_require_project_or_product_and_issuer(db_session):
    title = "Teradyne reports wafer test order cancellations"
    db_session.add_all(
        [
            _news(1, "TER wafer test orders"),
            _news(2, "WEC racer claims victory"),
            _news(3, "华峰测控：公司整体营收增长"),
            _news(4, "Teradyne quarterly sales rise"),
            _news(5, "WEC Energy Group issues power forecast"),
            _news(6, "Microsoft Port Washington transmission permit"),
            _news(7, title),
            _news(8, title.upper(), source="digitimes"),
            _news(9, "WEC Energy Group Ozaukee transmission line permit denied"),
            _news(10, "Teradyne wafer test orders increase", duplicate_of=7),
            _news(11, title + " today", fetched_at=datetime(2027, 1, 1)),
            _news(12, title + " last week", published_at=datetime(2026, 12, 5, 10)),
        ]
    )
    db_session.flush()
    rows = service.compute_updates(db_session, LATE, NOW)["items"]
    assert len(rows) == 2 and {r["symbol"] for r in rows} == {"TER.US", "WEC.US"}
    assert all(r["kind"] == "headline" and "反例" in r["basis"] for r in rows)


def test_six_bounded_shared_reads(db_session):
    statements = []

    def inspect(_conn, _cursor, stmt, *_):
        statements.append(stmt.lower())

    conn = db_session.connection()
    event.listen(conn, "before_cursor_execute", inspect)
    try:
        service.compute_updates(db_session, LATE, NOW)
    finally:
        event.remove(conn, "before_cursor_execute", inspect)
    assert len(statements) == 6 and all(s.startswith("select") for s in statements)
    assert all("limit" in s and "full_content" not in s for s in statements[1:])


def test_route_auth_no_store_and_allowlist(db_session, monkeypatch):
    app = FastAPI()
    app.include_router(api.router, prefix="/ai-chain")
    app.dependency_overrides[get_db] = lambda: db_session
    sample = service.compute_updates(db_session, EARLY, NOW)
    monkeypatch.setattr(service, "compute_updates", lambda db, baseline: sample)
    client = TestClient(app)
    url = "/ai-chain/transmission?baseline="
    assert client.get(url + EARLY).status_code == 401
    app.dependency_overrides[get_current_user] = lambda: object()
    assert client.get(url + "2099-12-31").status_code == 422
    assert client.get(url + EARLY + "&baseline=" + LATE).status_code == 422
    r = client.get(url + EARLY)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "private, no-store"
    assert r.json()["items"][0]["kind"] == "exhibit"
