"""Offline fixtures for official listings and optional Q3 extraction."""

import json
from unittest.mock import MagicMock

import pytest

from app.data.providers import exchange_provider
from app.data.providers.exchange_provider import ExchangeProvider, exchange_pdf_url
from app.models.cninfo_report import CninfoReport
from app.services.exchange_q3 import inspect_q3, reconcile_q3
from app.services.filing_changes import compare_filings
from scripts import exchange_q3

_SSE = "https://static.sse.com.cn/disclosure/listedinfo/announcement/c/new/2025-10-31/600519_20251031_ABCD.pdf"
_SZSE = "https://disc.static.szse.cn/download/disc/disk03/finalpage/2025-10-28/abc-def.PDF"
_TITLE = "测试股份有限公司2025年第三季度报告"


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(ExchangeProvider, "_pace", lambda _: None)
    session = MagicMock()
    session.get.return_value.status_code = 200
    session.get.return_value.json.return_value = {
        "pageHelp": {
            "data": [
                [
                    {
                        "SECURITY_CODE": "600519",
                        "SSEDATE": "2025-10-31",
                        "ORG_BULLETIN_ID": "123",
                        "TITLE": _TITLE,
                        "URL": _SSE.removeprefix("https://static.sse.com.cn"),
                    }
                ]
            ]
        }
    }
    return ExchangeProvider(session)


def make_pdf(code="000001"):
    import pymupdf

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text(
            (20, 20),
            f"证券代码：{code}\n{_TITLE}\n"
            + "营业收入持续增长。" * 4
            + "\n"
            + ("财务报告数据" * 5 + "\n") * 35,
            fontname="china-s",
        )
        return pdf.tobytes()


def serve_pdf(provider, content, status=200):
    response = provider.session.get.return_value.__enter__.return_value
    response.status_code = status
    response.headers = {}
    response.iter_content.return_value = [content[:12], content[12:]]


def test_listing_insert_preview_repeat_and_enrich(provider, db_session):
    candidate = inspect_q3(provider, "600519.SH", 2025)
    assert candidate.announcement_id == "sse-123"
    assert candidate.adjunct_url == _SSE
    assert candidate.extracted_text is None
    assert candidate.extraction_status == "pending"
    assert reconcile_q3(db_session, candidate) == "would_insert"
    assert db_session.query(CninfoReport).count() == 0
    assert reconcile_q3(db_session, candidate, apply=True) == "inserted"
    snapshot = compare_filings(db_session, "600519.SH", "q3", None, None, "all")
    assert snapshot.current and not snapshot.current.has_text
    assert reconcile_q3(db_session, candidate, apply=True) == "already_present"
    serve_pdf(provider, make_pdf("600519"))
    verified = inspect_q3(provider, "600519.SH", 2025, extract=True)
    assert reconcile_q3(db_session, verified) == "would_enrich"
    assert candidate.extraction_status == "pending"
    assert reconcile_q3(db_session, verified, apply=True) == "enriched"
    db_session.commit()
    assert reconcile_q3(db_session, verified, apply=True) == "already_present"
    assert db_session.query(CninfoReport).count() == 1
    assert candidate.extracted_text and candidate.extraction_status == "extracted"
    snapshot = compare_filings(db_session, "600519.SH", "q3", None, None, "all")
    assert snapshot.current and snapshot.current.has_text
    payload = json.loads(candidate.raw_payload)
    assert len(payload["sha256"]) == 64 and payload["item"]["ORG_BULLETIN_ID"] == "123"


def test_cninfo_preserved(provider, db_session):
    original = inspect_q3(provider, "600519.SH", 2025)
    original.announcement_id = "123"
    original.source = "cninfo"
    original.adjunct_url = "finalpage/2025-10-30/123.PDF"
    original.announcement_title = "公司：2025年第三季度报告（更正版）"
    original.extracted_text = "已有正文"
    db_session.add(original)
    db_session.commit()
    assert (
        reconcile_q3(db_session, inspect_q3(provider, "600519.SH", 2025), apply=True)
        == "already_present"
    )
    assert db_session.query(CninfoReport).one().extracted_text == "已有正文"


def test_szse_manual(provider):
    serve_pdf(provider, make_pdf())
    candidate = inspect_q3(provider, "000001.SZ", 2025, url=_SZSE, title=_TITLE, extract=True)
    assert candidate.extracted_text
    assert candidate.source == "szse"
    assert provider.session.post.call_count == 0
    assert not provider.session.get.call_args.kwargs["allow_redirects"]
    with pytest.raises(ValueError, match="证券代码"):
        inspect_q3(provider, "000002.SZ", 2025, url=_SZSE, title=_TITLE, extract=True)
    with pytest.raises(ValueError, match="extract"):
        inspect_q3(provider, "000001.SZ", 2025, url=_SZSE, title=_TITLE)


@pytest.mark.parametrize(
    "url",
    [
        _SSE.replace("https:", "http:"),
        _SSE + "?next=evil",
        _SSE.replace("20251031", "20251030"),
        _SSE.replace("static.sse.com.cn", "static.sse.com.cn.example.org"),
        _SZSE.replace("abc", "../abc"),
        _SZSE + "#test",
        "//example.test/file.pdf",
    ],
)
def test_disallow_invalid_pdf_urls(provider, url):
    assert exchange_pdf_url(url) is None
    with pytest.raises(ValueError):
        provider.download_pdf_bytes(url)
    provider.session.get.assert_not_called()


@pytest.mark.parametrize(
    ("content", "status"),
    [
        (b"<html>blocked</html>", 200),
        (b"%PDF-bad", 200),
        (b"", 302),
        (b"%PDF-1.7" + b"a" * 50 + b"%%EOF", 200),
    ],
)
def test_reject_invalid_pdf(provider, monkeypatch, content, status):
    monkeypatch.setattr(exchange_provider, "_MAX_PDF_BYTES", 35)
    serve_pdf(provider, content, status)
    with pytest.raises(ValueError):
        provider.download_pdf_bytes(_SZSE)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("SECURITY_CODE", "600000"),
        ("TITLE", _TITLE + "摘要"),
        ("TITLE", _TITLE + "（修订版）"),
        ("SSEDATE", "2025-10-28"),
        ("URL", _SZSE),
        ("TITLE", "2024年第三季度报告"),
    ],
)
def test_mismatched_listings(provider, field, value):
    provider.session.get.return_value.json.return_value["pageHelp"]["data"][0][0][field] = value
    with pytest.raises(ValueError):
        inspect_q3(provider, "600519.SH", 2025)


def test_szse_listing_and_403(provider):
    resp = provider.session.post.return_value
    resp.status_code = 200
    resp.json.return_value = {
        "data": [
            {
                "title": _TITLE,
                "publishTime": "2025-10-28 00:00:00",
                "secCode": ["000001"],
                "attachPath": _SZSE.removeprefix("https://disc.static.szse.cn"),
            }
        ]
    }
    row = inspect_q3(provider, "000001.SZ", 2025)
    assert row.source == "szse" and row.adjunct_url == _SZSE
    resp.status_code = 403
    with pytest.raises(ValueError, match="403"):
        inspect_q3(provider, "000001.SZ", 2025)


def test_cli_default_no_db(provider, monkeypatch, capsys):
    db = MagicMock()
    monkeypatch.setattr(exchange_q3, "SessionLocal", db)
    monkeypatch.setattr(exchange_q3, "ExchangeProvider", lambda _: provider)
    monkeypatch.setattr("sys.argv", ["exchange_q3", "600519.SH", "2025"])
    assert exchange_q3.main() == 0
    db.assert_not_called()
    assert json.loads(capsys.readouterr().out)["action"] == "preview"


def test_existing_announcement_requires_unambiguous_same_title_and_day(monkeypatch):
    from datetime import date

    provider = ExchangeProvider()
    day = date(2025, 10, 28)
    rows = [{"title": _TITLE + "摘要", "date": day, "url": _SZSE}]
    monkeypatch.setattr(provider, "announcements", lambda *_: rows)

    def match():
        return provider.find_report_pdf("000333.SZ", day, _TITLE, tolerance_days=0)

    assert match() is None
    rows.append({"title": _TITLE, "date": day, "url": _SZSE})
    assert match() == _SZSE
    rows.append({"title": _TITLE, "date": day, "url": _SZSE.replace("abc-def", "other")})
    assert match() is None
