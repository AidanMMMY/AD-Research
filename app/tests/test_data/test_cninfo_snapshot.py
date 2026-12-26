import json
from datetime import date

import pytest

from app.data.pipelines.cninfo_reports import CninfoReportsPipeline
from app.data.providers.cninfo_provider import CninfoProvider, _date_slices
from app.models.cninfo_report import CninfoReport
from app.services.cninfo_report_service import CninfoReportService

DAY = date(2026, 10, 30)
ITEM = {
    "orgId": "gssz0000761",
    "secCode": "000761",
    "announcementTime": 1793289600000,
    "announcementTitle": "2024年三季度报告（修订版）",
    "adjunctUrl": "finalpage/2026-10-30/1225740874.PDF",
    "announcementId": "1225740874",
}


def test_snapshot_validates_before_insert_and_keeps_existing_rows(
    db_session, tmp_path, monkeypatch
):
    from scripts.cninfo_snapshot import export_snapshot, insert_snapshot, read_snapshot

    path = tmp_path / "snapshot.jsonl"

    def post(self, data, **kwargs):
        assert data["category"] == "category_sjdbg_szsh"
        return {"announcements": [ITEM], "totalAnnouncement": 1, "hasMore": False}

    monkeypatch.setattr(CninfoProvider, "_post_form", post)
    export_snapshot(DAY, DAY, "q3", path)
    rows = read_snapshot(path)
    assert insert_snapshot(db_session, rows) == 1
    report = db_session.query(CninfoReport).one()
    assert report.ts_code == "000761.SZ" and report.fiscal_year == 2024
    report.announcement_title = "keep"
    db_session.commit()
    assert insert_snapshot(db_session, rows) == 0
    assert db_session.query(CninfoReport).one().announcement_title == "keep"
    raw = json.loads(path.read_text())
    for extra in [
        {"adjunct_url": "https://bad.invalid/1225740874.pdf"},
        {"ts_code": "000761.SH"},
        {"announcement_time": "broken"},
        {"source": "szse"},
        {"file_path": "/tmp/a"},
    ]:
        path.write_text(json.dumps(raw | extra))
        with pytest.raises(ValueError):
            read_snapshot(path)


def test_no_mapped_stocks_is_not_a_verified_empty_scan(db_session, monkeypatch):
    monkeypatch.setattr(
        "app.services.cninfo_report_service.get_all_org_id_universe", lambda: ["600519.SH"]
    )
    provider = CninfoProvider()
    monkeypatch.setattr(provider, "fetch_market_reports", lambda *_: [{"sec_code": "00761"}])
    result = CninfoReportsPipeline(
        db_session, service=CninfoReportService(db_session, provider)
    ).run()
    assert not result.success


def test_cninfo_rejects_other_sources_for_download(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.cninfo_report_service._DEFAULT_PDF_DIR", tmp_path)

    def forbidden(*args, **kwargs):
        pytest.fail("should never try to download")

    monkeypatch.setattr("app.services.cninfo_report_service.requests.get", forbidden)
    report = CninfoReport(
        ts_code="000761.SZ",
        stock_code="000761",
        announcement_id="szse-1",
        announcement_title="2026年三季度报告",
        adjunct_url="https://disc.static.szse.cn/x.pdf",
        announcement_time=DAY,
        adjunct_type="q3",
        source="szse",
    )
    db_session.add(report)
    db_session.commit()
    service = CninfoReportService(db_session)
    assert service.list_reports_for_download("000761.SZ", DAY) == []
    assert service.download_pdf(report.id) is None
    assert service.download_with_fallback(report.id)["path"] is None


def test_leap_day_slices():
    slices = list(_date_slices(date(2024, 2, 29), date(2026, 3, 1)))
    assert slices[0][0] == date(2024, 2, 29) and slices[-1][-1] == date(2026, 3, 1)


def test_stock_backfill_rejects_another_security(db_session, monkeypatch):
    provider = CninfoProvider()
    monkeypatch.setattr(
        provider, "_post_form", lambda *_a, **_kw: {"announcements": [ITEM], "totalAnnouncement": 1}
    )
    with pytest.raises(RuntimeError):
        CninfoReportService(db_session, provider).fetch_for_stock("600519.SH", DAY, DAY)
    assert db_session.query(CninfoReport).count() == 0


@pytest.mark.parametrize("kind", ["q3", "all"])
def test_backfill_aborts_immediately_on_denial(db_session, monkeypatch, kind):
    from types import SimpleNamespace

    from app.tasks import cninfo

    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        return SimpleNamespace(status_code=403)

    monkeypatch.setattr(cninfo, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(cninfo, "_load_ts_codes", lambda: ["000761.SZ", "600519.SH"])
    monkeypatch.setattr("app.data.providers.cninfo_provider.requests.post", post)
    monkeypatch.setattr(CninfoProvider, "_pace", lambda self: None)
    with pytest.raises(RuntimeError, match="403"):
        cninfo.backfill_cninfo_reports.run(0, 2, 1, kind)
    assert len(calls) == 1


def test_refresh_never_mutates_a_different_security_on_id_conflict(db_session):
    service = CninfoReportService(db_session)
    row = {
        "sec_code": "000761",
        "announcement_time": ITEM["announcementTime"],
        "adjunct_type": "q3",
        "announcement_id": "123",
        "announcement_title": "keep",
        "adjunct_url": "finalpage/2026-10-30/123.PDF",
    }
    service._upsert(row, "000761.SZ", "000761", "org")
    with pytest.raises(RuntimeError):
        service._upsert(
            row | {"sec_code": "600519", "announcement_title": "wrong"},
            "600519.SH",
            "600519",
            "other",
        )
    assert db_session.query(CninfoReport).one().announcement_title == "keep"


def test_unknown_source_error_is_not_stored_verbatim_in_etl_log(db_session, monkeypatch):
    def bad(*a, **kw):
        raise Exception("secret details")

    service = CninfoReportService(db_session)
    monkeypatch.setattr(service, "refresh_market_reports", bad)
    pipeline = CninfoReportsPipeline(db_session, service=service)
    result = pipeline.run()
    assert not result.success and "secret details" not in result.error


def test_stock_incomplete_page_fails_before_writing(monkeypatch):
    provider = CninfoProvider()
    monkeypatch.setattr(
        provider,
        "_post_form",
        lambda *_a, **_kw: {"announcements": [ITEM], "totalAnnouncement": 2, "hasMore": False},
    )
    with pytest.raises(RuntimeError, match="incomplete"):
        provider.fetch_announcements("gssz0000761", DAY, DAY, "q3", strict=True)


def test_missing_static_universe_fails_without_network(monkeypatch):
    from pathlib import Path

    from app.services import cninfo_report_service as service

    monkeypatch.setattr(Path, "read_text", lambda *a, **kw: "{}")
    monkeypatch.setattr(service, "get_hs300_cs500_universe", lambda: pytest.fail("offline only"))
    with pytest.raises(RuntimeError):
        service.get_all_org_id_universe()


def test_stock_ignores_misleading_revision_date(db_session):
    row = {
        "sec_code": "000761",
        "announcement_time": ITEM["announcementTime"],
        "adjunct_type": "annual",
        "announcement_id": "123",
        "announcement_title": "2026年10月修订的2023年年度报告",
        "adjunct_url": "finalpage/2026-10-30/123.PDF",
    }
    CninfoReportService(db_session)._upsert(row, "000761.SZ", "000761", "org")
    assert db_session.query(CninfoReport).one().fiscal_year == 2023


@pytest.mark.parametrize(
    "content", [b"<html>blocked", b"%PDF-1.5 incomplete", b"", b"%PDF-1.7 body %%EOF"]
)
def test_cninfo_stores_only_complete_pdf(tmp_path, content):
    from unittest.mock import Mock

    from app.services.cninfo_report_service import _store_pdf

    response = Mock()
    response.iter_content.return_value = [content[:2], content[2:]]
    target = tmp_path / "existing.pdf"
    target.write_bytes(b"preserve")
    if content.endswith(b"%%EOF"):
        with pytest.raises(ValueError, match="different original"):
            _store_pdf(response, target)
        assert target.read_bytes() == b"preserve"
        new = tmp_path / "new.pdf"
        assert _store_pdf(response, new) == len(content)
        assert _store_pdf(response, new) == len(content)
        assert new.read_bytes() == content
        return
    else:
        with pytest.raises(ValueError):
            _store_pdf(response, target)
        assert target.read_bytes() == b"preserve"
    assert list(tmp_path.iterdir()) == [target]


def test_mapping_includes_chinext_even_when_issuer_has_multiple_codes(monkeypatch):
    from scripts import build_cninfo_org_id_map as mapping

    listings = [
        {"category": "A股", "code": "300114", "orgId": "issuer1"},
        {"category": "A股", "code": "302132", "orgId": "issuer1"},
        {"category": "A股", "code": "301000", "orgId": "issuer2"},
        {"category": "港股", "code": "03010", "orgId": "issuer2"},
    ]
    monkeypatch.setattr(mapping, "_fetch_json", lambda url: {"stockList": listings})
    assert mapping._build_mapping(mapping._collect_stock_lists()) == {
        "300114.SZ": "issuer1",
        "302132.SZ": "issuer1",
        "301000.SZ": "issuer2",
    }
