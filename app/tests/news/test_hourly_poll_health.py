"""Restart fairness, source diagnostics, and safe reporting for hourly RSS groups."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import httpx
import pytest
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import sessionmaker

from app.api.v1.news import _worker_status_row
from app.core import database, redis_client, scheduler
from app.models.etl import ETLLog
from app.services.news import scheduler_jobs as jobs
from app.services.news.sources import global_rss_batch as rss


@pytest.fixture(autouse=True)
def local_sessions(monkeypatch, db_session):
    factory = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(scheduler, "SessionLocal", factory)


def test_hourly_batches_keep_last_attempt_across_restarts(db_session, monkeypatch):
    now = datetime.now(UTC)
    batch = "news_global_rss_b_60m"
    for minutes, status in [(5, "failed"), (32, "success"), (-10, "running")]:
        db_session.add(
            ETLLog(job_name=batch, start_time=now - timedelta(minutes=minutes), status=status)
        )
    db_session.commit()
    trigger = IntervalTrigger(minutes=60, jitter=600)
    rss_job = Mock(id=batch, trigger=trigger)
    other = Mock(id="news_other", trigger=trigger)
    cron = Mock(id="news_discovery_10m", trigger=CronTrigger(minute=44))
    monkeypatch.setattr(scheduler.scheduler, "get_jobs", lambda: [rss_job, other, cron])
    scheduler._stagger_interval_jobs()
    due = rss_job.modify.call_args.kwargs["next_run_time"]
    assert now + timedelta(minutes=55) <= due < now + timedelta(minutes=56)
    assert other.modify.call_args.kwargs["next_run_time"] < now + timedelta(minutes=10)
    cron.modify.assert_not_called()


def test_poll_history_failure_keeps_regular_stagger(monkeypatch):
    job = Mock(id="news_global_rss_a_60m", trigger=IntervalTrigger(minutes=60))
    monkeypatch.setattr(scheduler.scheduler, "get_jobs", lambda: [job])
    monkeypatch.setattr(scheduler, "_rss_last_starts", Mock(side_effect=RuntimeError))
    scheduler._stagger_interval_jobs()
    job.modify.assert_called_once()


class Cache(dict):
    def exists(self, *keys):
        return any(k in self for k in keys)

    def set(self, key, value, ex):
        self[key] = ex


async def test_refusal_defers_shared_host_but_missing_feed_does_not(monkeypatch):
    calls = []

    def request(req):
        calls.append(req.url.path)
        if req.url.path == "/bad":
            return httpx.Response(404)
        if req.url.path == "/busy":
            return httpx.Response(429, headers={"Retry-After": "9000"})
        return httpx.Response(200, text="<rss><channel/></rss>")

    monkeypatch.setitem(
        rss.GLOBAL_RSS_BATCHES,
        "sample",
        [
            (slug, slug, "https://example.org/" + slug, "en", "us")
            for slug in ["bad", "quiet", "busy", "later"]
        ],
    )
    cache = Cache()
    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        crawler = rss.GlobalRssBatchCrawler("sample", client=client, state=cache, delay_seconds=0)
        assert await crawler.fetch_recent() == []
    assert calls == ["/bad", "/quiet", "/busy"]
    assert [s["status"] for s in crawler.outcomes.values()] == [
        "http_404",
        "empty",
        "http_429",
        "cooldown",
    ]
    assert cache["news:discovery:v1:host:example.org"] == 9000
    assert cache["news:rss:defer:global_bad"] == 86400


@pytest.mark.parametrize(
    ("errors", "deferred", "status"),
    [(1, 0, "partial"), (2, 0, "failed"), (0, 2, "skipped"), (0, 0, "success"), (0, 1, "partial")],
)
def test_discovery_distinguishes_quiet_failures_and_deferrals(db_session, errors, deferred, status):
    job = "news_discovery_10m"
    counts = {"attempted": 2 - deferred, "errors": errors, "deferred": deferred}
    jobs._record_etl(job)(lambda: dict(counts, written=0, fetched=0))()
    result = _worker_status_row(db_session, job, "")
    assert result["last_status"] == status
    assert result["last_feeds"] == counts
    assert result["last_records"] == 0


def test_partial_batch_retains_write_counts_and_no_raw_response(db_session, monkeypatch):
    monkeypatch.setattr(redis_client, "get_redis_client", Cache)

    async def fake(self):
        self.outcomes = {
            "global_quiet": {"status": "empty", "candidates": 0},
            "global_broken": {"status": "http_403", "candidates": 0},
            "global_new": {"status": "candidates", "candidates": 2},
        }
        return [1, 2]

    def write(rows, *, by_source):
        by_source["global_new"] = 1
        return 1

    monkeypatch.setattr(rss.GlobalRssBatchCrawler, "fetch_recent", fake)
    monkeypatch.setattr(jobs, "_write_to_db", write)
    jobs.run_global_rss_c_crawl()
    log = db_session.query(ETLLog).one()
    assert log.status == "partial" and log.records_count == 1
    assert log.extra_data["feed_outcomes"]["global_new"]["written"] == 1
    result = _worker_status_row(db_session, log.job_name, "")
    assert result["last_fetched"] == 2 and result["last_feeds"]["errors"] == 1
    assert "global_broken" not in str(result)


def test_hourly_audit_does_not_attribute_a_batch_success_to_every_feed(db_session, monkeypatch):
    from scripts.audit_hourly_news import audit

    now = datetime.now(UTC)
    source = "global_antara_biz"
    monkeypatch.setenv("NEWS_WORLD_RSS_SOURCES", source)
    for age in [138, 81, 21]:
        db_session.add(
            ETLLog(
                job_name="news_global_rss_c_60m",
                status="success",
                start_time=now - timedelta(minutes=age),
                extra_data={
                    "feed_outcomes": {
                        source: {
                            "status": "empty",
                            "candidates": 0,
                            "written": 0,
                            "text": "private-news",
                        }
                    }
                },
            )
        )
    db_session.commit()
    out = audit(db_session, now)
    assert out["batches_24h"]["c"]["gaps_under_hour"] == 1
    assert out["feeds"][source]["last_batch_observation"]["status"] == "empty"
    assert out["feeds"]["global_voices_it"]["last_batch_observation"] is None
    assert out["feeds"][source]["stored_24h"] == 0
    assert "private-news" not in str(out)
