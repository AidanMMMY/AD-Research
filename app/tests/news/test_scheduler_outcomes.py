"""News job outcomes must survive the scheduler's zero-count fallback."""

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

from app.api.v1 import news
from app.core import database
from app.models.etl import ETLLog
from app.services.news import scheduler_jobs as jobs


@pytest.fixture(autouse=True)
def local_sessions(monkeypatch, db_session):
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db_session.get_bind()))


def stub_fetch(monkeypatch, result):
    def run(coro):
        coro.close()
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(jobs, "_run_async", run)


def test_http_refusal_is_visible_without_request_url(monkeypatch, db_session, caplog):
    request = httpx.Request("GET", "https://example.invalid/feed?key=private-example")
    response = httpx.Response(403, request=request)
    with pytest.raises(httpx.HTTPStatusError) as failure:
        response.raise_for_status()
    stub_fetch(monkeypatch, failure.value)
    assert jobs.run_coindesk_crawl() == {"fetched": 0, "written": 0}
    status = news._worker_status_row(db_session, "news_coindesk_5m", "")
    assert status["last_status"] == "failed"
    assert status["last_error"] == "HTTP 403"
    assert status["last_records"] == 0
    assert "private-example" not in caplog.text


def test_connection_error_is_visible_in_both_health_tables(monkeypatch, db_session):
    stub_fetch(monkeypatch, httpx.ConnectError("private-example"))
    jobs.run_wallstreetcn_crawl()
    job = "news_wallstreetcn_5m"
    assert any(k in job for k in news._WORKER_KEYWORDS)
    assert "wallstreetcn" in news._NEWS_SOURCES
    assert news._WORKER_JOB_TO_SOURCE[job] == "wallstreetcn"
    status = news._worker_status_row(db_session, job, "")
    assert status["last_status"] == "failed"
    assert status["last_error"] == "ConnectError"
    source = news._source_health_row(db_session, "wallstreetcn")
    assert source["job_id"] == job
    assert source["latest_etl"]["status"] == "failed"
    assert source["latest_etl"]["error_msg"] == "ConnectError"


@pytest.mark.parametrize("articles", [[], [object()]])
def test_successful_empty_or_duplicate_poll_is_not_failure(monkeypatch, db_session, articles):
    stub_fetch(monkeypatch, articles)
    monkeypatch.setattr(jobs, "_write_to_db", lambda _: 0)
    assert jobs.run_coindesk_crawl() == {"fetched": len(articles), "written": 0}
    row = db_session.query(ETLLog).one()
    assert (row.status, row.records_count, row.error_msg) == ("success", 0, None)


@pytest.mark.parametrize("result,expected", [([], "skipped"), (httpx.ReadTimeout("x"), "failed")])
def test_batch_distinguishes_empty_from_failed(monkeypatch, db_session, result, expected):
    stub_fetch(monkeypatch, result)
    jobs._global_rss_batch_job("news_global_rss_a_60m", "a")()
    row = db_session.query(ETLLog).one()
    assert row.status == expected
    if expected == "failed":
        assert row.error_msg == "ReadTimeout"
    else:
        assert row.extra_data["reason"] == "no_articles"


def test_strict_job_still_propagates_after_recording(monkeypatch, db_session):
    stub_fetch(monkeypatch, ValueError("private-example"))
    with pytest.raises(ValueError):
        jobs.run_huxiu_crawl()
    row = db_session.query(ETLLog).one()
    assert (row.status, row.error_msg) == ("failed", "ValueError")


def test_failed_article_commit_is_not_a_successful_empty_poll(monkeypatch, db_session):
    from datetime import UTC, datetime

    from app.services.news._model_loader import NewsArticle
    from app.services.news.crawler.types import RawArticle

    raw = RawArticle("test", "https://example.org/commit", "new", datetime.now(UTC))
    stub_fetch(monkeypatch, [raw])
    writer = database.SessionLocal()
    sessions = iter([database.SessionLocal(), writer])
    monkeypatch.setattr(database, "SessionLocal", lambda: next(sessions))

    def fail_commit():
        raise RuntimeError("private-example")

    monkeypatch.setattr(writer, "commit", fail_commit)
    assert jobs.run_coindesk_crawl() == {"fetched": 0, "written": 0}
    row = db_session.query(ETLLog).one()
    assert (row.status, row.error_msg) == ("failed", "RuntimeError")
    assert db_session.query(NewsArticle).count() == 0


@pytest.mark.parametrize(
    ("job", "err", "reason"),
    [
        ("news_coindesk_5m", "HTTP 403", "http_403_cooldown"),
        ("news_wallstreetcn_5m", "ConnectError", "connection_cooldown"),
    ],
)
def test_refusals_only_slow_known_sources_until_next_probe(db_session, job, err, reason):
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    for mins in [15, 10, 5]:
        db_session.add(
            ETLLog(
                job_name=job,
                start_time=now - timedelta(minutes=mins),
                status="failed",
                error_msg=err,
            )
        )
    db_session.commit()
    calls = []

    @jobs._record_etl(job)
    def poll():
        calls.append(True)
        return {"fetched": 3, "written": 0}

    assert poll()["skip_reason"] == reason
    status = news._worker_status_row(db_session, job, "")
    assert status["last_status"] == "skipped"
    assert status["last_reason"] == reason
    assert not calls
    for row in db_session.query(ETLLog).filter_by(status="failed"):
        row.start_time = now - timedelta(minutes=31)
    db_session.commit()
    assert poll()["fetched"] == 3
    assert poll()["written"] == 0
    assert len(calls) == 2


def test_summary_skipped_articles_do_not_hide_writes(monkeypatch, db_session):
    from app.services.news import scheduler_summarize_news as summary

    monkeypatch.delenv("M3_TRIAL_USER_ID", raising=False)
    monkeypatch.setattr(
        summary, "run_summarize_pending", lambda: {"fetched": 4, "written": 2, "skipped": 2}
    )
    jobs.run_summarize_pending_job()
    row = db_session.query(ETLLog).one()
    assert (row.status, row.records_count, row.extra_data["skip_count"]) == ("success", 2, 2)


def test_ai_drains_skip_before_model_access(monkeypatch, db_session):
    monkeypatch.setenv("M3_TRIAL_USER_ID", "77")
    jobs.run_summarize_pending_job()
    assert (
        news._worker_status_row(db_session, "news_summarize_10m", "")["last_reason"]
        == "personal_trial"
    )


def test_xueqiu_skip_and_written_counts(db_session):
    from app.services.news.scheduler_xueqiu_sync import _record_etl

    _record_etl("missing")(lambda: {"skip_reason": "missing_credentials"})()
    _record_etl("valid")(lambda: {"posts": 5, "written": 2})()
    row = news._worker_status_row(db_session, "missing", "")
    assert (row["last_status"], row["last_reason"]) == ("skipped", "missing_credentials")
    row = news._worker_status_row(db_session, "valid", "")
    assert (row["last_records"], row["last_fetched"]) == (2, 5)


def test_multilingual_etl_counts_fields_without_copying_model_payload(db_session):
    @jobs._record_etl("news_translate_multilingual_1m")
    def translate():
        return {
            "fetched": 3, "written": 1, "titles_requested": 3, "bodies_requested": 2,
            "titles": 1, "bodies": 1, "fields_missing": 1, "fields_rejected": 2,
            "fields_unapplied": -1, "invalid_response": False, "answer": "private",
            "rejected_numbers": 2, "rejected_other": "private", "duplicate_keys": 0,
        }

    translate()
    row = db_session.query(ETLLog).one()
    assert row.records_count == 1
    counts = dict(row.extra_data)
    counts.pop("duration_seconds")
    assert counts == {
        "fetched": 3, "titles_requested": 3, "bodies_requested": 2,
        "titles": 1, "bodies": 1, "fields_missing": 1, "fields_rejected": 2,
        "rejected_numbers": 2, "duplicate_keys": 0,
    }


@pytest.mark.parametrize(
    ("field", "label", "writes"),
    [
        ("invalid_summary", "摘要未通过中文与格式检查", 0),
        ("model_failure", "摘要生成未返回有效内容", 1),
        ("processing_error", "摘要处理异常", 0),
    ],
)
def test_summary_empty_and_partial_outputs_are_visible(
    monkeypatch, db_session, field, label, writes
):
    from app.services.news import scheduler_summarize_news as summary

    monkeypatch.delenv("M3_TRIAL_USER_ID", raising=False)
    monkeypatch.setattr(
        summary, "run_summarize_pending",
        lambda: {"fetched": writes + 1, "written": writes, "skipped": 1, field: 1,
                 "untrusted": "private-example"},
    )
    jobs.run_summarize_pending_job()
    row = db_session.query(ETLLog).one()
    assert row.status == ("partial" if writes else "failed")
    assert row.records_count == writes and row.extra_data[field] == 1
    assert "untrusted" not in row.extra_data
    status = news._worker_status_row(db_session, "news_summarize_10m", "")
    assert status["last_error"] == label


@pytest.mark.parametrize("writes,expected", [(0, "failed"), (1, "partial")])
def test_rejected_translations_are_not_recorded_as_success(db_session, writes, expected):
    @jobs._record_etl("news_translate_multilingual_1m")
    def translate():
        return {"written": writes, "fields_rejected": 1, "body_number_errors": 1}

    translate()
    row = db_session.query(ETLLog).one()
    assert row.status == expected and row.error_msg == "fields_rejected"
    assert row.extra_data["body_number_errors"] == 1
