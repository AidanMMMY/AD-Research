from datetime import date
from unittest.mock import Mock

import pytest

from app.data.providers import filing_mirrors as feeds
from app.data.providers.disclosure_http import Paused, check_response
from app.models.cninfo_report import CninfoReport
from app.services import disclosure_refresh as job
from app.services.news._model_loader import NewsArticle, NewsArticleSymbol


def test_denials_pause_all_callers():
    state = Mock()
    for status in (403, 429):
        check = Mock(status_code=status, headers={"Retry-After": "320"})
        with pytest.raises(Paused):
            check_response(state, "sina", check)
        assert state.set.call_args.args[1] == str(status)
        assert state.set.call_args.kwargs == ({"ex": 320} if status == 429 else {})


def test_period_and_priority_window():
    ranks = {"000333.SZ": 0, "600519.SH": 3}
    day = date(2026, 10, 30)
    assert list(job.schedule_jobs(day, ranks, {}, 7)) == []
    stamps = dict.fromkeys(ranks, "20261030")
    assert len(list(job.schedule_jobs(day, ranks, stamps, 7))) == 1
    assert len(list(job.schedule_jobs(day, ranks, stamps, 22))) == 2
    backlog = list(job.schedule_jobs(day, ranks, {}, 17))
    assert backlog[0][0] == "000333.SZ"
    assert backlog[0][1:3] == (date(2026, 9, 30), "q3")
    assert backlog[2][1:3] == (date(2025, 9, 30), "q3")
    for i, k in enumerate(
        ["2025年年度报告", "2026年半年度报告", "2026年一季度报告", "2026年三季度报告"]
    ):
        assert feeds.classify(k)[1] == list(feeds.PERIODS)[i]
        assert feeds.classify(k + "摘要") is None
        assert feeds.classify(k + "（修订版）")[2]


def test_preserve_and_dedup(db_session, tmp_path, monkeypatch):
    from dataclasses import replace

    monkeypatch.setattr(job, "_DEFAULT_PDF_DIR", tmp_path)
    monkeypatch.setattr(job.evidence, "RESERVE", 0)
    item = feeds.Filing(
        "000333.SZ",
        2026,
        "q3",
        "美的：2026年三季度报告",
        date(2026, 10, 30),
        "eastmoney",
        "AN202610291831184591",
        "https://pdf.dfcfw.com/pdf/H2_AN202610291831184591_1.pdf",
    )
    assert job.store(db_session, item) == 1
    other = replace(item, source="sina", reference="12680652")
    assert job.store(db_session, other, b"document", "text") == 1
    assert job.store(db_session, item, b"overwrite", "other") == 0
    assert db_session.query(CninfoReport).one().extracted_text == "text"
    revision = replace(item, reference="second", revised=True, title=item.title + "（修订版）")
    assert job.store(db_session, revision) == 1
    assert db_session.query(CninfoReport).count() == 2
    with pytest.raises(ValueError):
        feeds.verified_pdf(item, b"<html>not a PDF</html>")


def test_manual_refresh_queues_guarded_job(monkeypatch):
    from fastapi import HTTPException

    from app.api.v1 import cninfo_reports as api
    from app.tasks.cninfo import refresh_disclosures

    monkeypatch.setenv("DISCLOSURE_GUARDS", "1")
    client, enqueue = Mock(), Mock()
    client.set.side_effect = [True, False, True]
    monkeypatch.setattr(api, "get_redis_client", lambda: client)
    monkeypatch.setattr(refresh_disclosures, "apply_async", enqueue)
    assert api.refresh_cninfo_reports() == {"status": "queued"}
    enqueue.assert_called_once_with(kwargs={"history": True}, expires=600)
    with pytest.raises(HTTPException) as err:
        api.refresh_cninfo_reports()
    assert err.value.status_code == 409
    enqueue.side_effect = RuntimeError()
    with pytest.raises(HTTPException) as err:
        api.refresh_cninfo_reports()
    assert err.value.status_code == 503
    client.delete.assert_called_once_with("filings:v1:manual")


def test_verified_filing_becomes_single_sourced_news(db_session, tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.core import database
    from app.services.news.scheduler_jobs import run_cninfo_crawl

    monkeypatch.setattr(job, "_DEFAULT_PDF_DIR", tmp_path)
    monkeypatch.setattr(job.evidence, "RESERVE", 0)
    monkeypatch.setattr(database, "SessionLocal", lambda: db_session)
    item = feeds.Filing(
        "000333.SZ",
        2026,
        "q3",
        "美的集团：2026年三季度报告",
        date(2026, 10, 30),
        "eastmoney",
        "AN202610291831184591",
        "https://pdf.dfcfw.com/pdf/H2_AN202610291831184591_1.pdf",
    )
    job.store(db_session, item, b"pdf", "本期收入及经营情况")
    db_session.query(CninfoReport).one().announcement_time = datetime.now(UTC) - timedelta(hours=1)
    db_session.commit()
    assert run_cninfo_crawl.__wrapped__()["written"] == 1
    assert run_cninfo_crawl.__wrapped__()["written"] == 0
    article = db_session.query(NewsArticle).one()
    assert article.source == "eastmoney_filings"
    assert article.full_content == "本期收入及经营情况"
    assert db_session.query(NewsArticleSymbol).filter_by(match_type="filing_metadata").count() == 1


def test_priority_rotation_preserves_higher_tiers():
    ranks = {"A": 0, "B": 2, "C": 2}
    one = list(job.schedule_jobs(date(2026, 11, 16), ranks, {}, 17))
    two = list(job.schedule_jobs(date(2026, 11, 17), ranks, {}, 17))
    assert one[0][0] == two[0][0] == "A" and one[1][0] != two[1][0]


def test_mislabelled_history_never_triggers_duplicate_download(db_session):
    row = CninfoReport(
        ts_code="000333.SZ",
        stock_code="000333",
        announcement_id="42",
        adjunct_url="https://example.invalid/42.pdf",
        announcement_title="2026年半年度报告",
        announcement_time=job.datetime(2026, 8, 30, tzinfo=job.UTC),
        fiscal_year=2025,
        adjunct_type="semi",
        is_periodic=True,
        extracted_text="retained",
    )
    db_session.add(row)
    db_session.commit()
    assert job.existing(db_session, "000333.SZ", 2026, "semi") == [row]
    assert not job.existing(db_session, "000333.SZ", 2025, "semi")


def test_new_text_is_not_sliced_at_legacy_limit(tmp_path, db_session, monkeypatch):
    monkeypatch.setattr(job, "_DEFAULT_PDF_DIR", tmp_path)
    monkeypatch.setattr(job.evidence, "RESERVE", 0)
    item = feeds.Filing(
        "000333.SZ",
        2026,
        "q3",
        "2026年第三季度报告",
        date(2026, 10, 30),
        "eastmoney",
        "sample",
        "https://example.invalid",
    )
    with pytest.raises(ValueError):
        job.store(db_session, item, b"pdf", " ")
    db_session.rollback()
    text = "x" * 200000 + "closing"
    assert job.store(db_session, item, b"pdf", text) == 1
    assert db_session.query(CninfoReport).one().extracted_text == text
