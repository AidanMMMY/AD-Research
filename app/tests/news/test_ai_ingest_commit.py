"""Article insert, contention, failed commit and natural poll accounting."""

from datetime import UTC, datetime
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core import database, redis_client, scheduler
from app.models.etl import ETLLog
from app.services.news import scheduler_jobs as jobs
from app.services.news._model_loader import NewsArticle
from app.services.news.crawler.types import RawArticle
from app.services.news.ingest_batch import persist_batch
from app.services.news.newsroom import desk
from app.services.news.normalizer import NewsNormalizer
from app.services.news.sources import ai_cn_batch, ai_us_batch


def article(key, url=None, source="a"):
    return RawArticle(source, "https://example.org/" + (url or key), key, datetime.now(UTC), key)


@pytest.fixture
def hooks(monkeypatch, db_session):
    factory = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(database, "SessionLocal", factory)
    calls = Mock()
    monkeypatch.setattr(desk, "committed", calls.desk)
    monkeypatch.setattr(
        "app.services.news.scheduler_fetch_full_content.fetch_full_content_for_ids", calls.fetch
    )
    monkeypatch.setattr(
        "app.services.news.scheduler_translate_news.auto_translate_for_ids", calls.translate
    )
    return calls


def test_duplicate_middle_keeps_both_sides_and_exact_ids(db_session, hooks):
    rows = [
        article("L"),
        article("L", "alt"),
        article("diff", "L"),
        article("other", "L", "b"),
        article("R"),
        article("x", source="b"),
    ]
    stats = {}
    sums = {}
    assert jobs._write_to_db(rows, by_source=sums, outcomes=stats) == 3
    ids = list(db_session.scalars(select(NewsArticle.id).order_by(NewsArticle.id)))
    assert len(ids) == 3
    assert stats == {
        "a": {"written": 2, "same_id": 1, "same_url": 1},
        "b": {"written": 1, "cross_source_url": 1},
    }
    assert sums == {"a": 2, "b": 1}
    hooks.fetch.assert_called_once_with(ids)
    hooks.translate.assert_called_once_with(ids)
    hooks.desk.assert_called_once_with("received", ids)
    assert jobs._write_to_db(rows, by_source=sums) == 0
    assert sums == {"a": 2, "b": 1}
    assert hooks.fetch.call_count == hooks.translate.call_count == 1


def test_lost_uniqueness_race_and_post_flush_failure(db_session, monkeypatch):
    original = NewsNormalizer._duplicate
    visited = set()

    def race(self, raw):
        if (
            raw.source_id == "collision" or raw.url.endswith("/alt")
        ) and raw.source_id not in visited:
            visited.add(raw.source_id)
            return None
        return original(self, raw)

    def symbols(self, row, raw):
        if raw.source_id == "bad":
            raise RuntimeError("after flush")

    monkeypatch.setattr(NewsNormalizer, "_duplicate", race)
    monkeypatch.setattr(NewsNormalizer, "_attach_symbols", symbols)
    outcomes = {}
    # Force both independent UNIQUE constraints past preflight.
    rows = [
        article("L"),
        article("collision", "L", "b"),
        article("L", "alt"),
        article("bad"),
        article("R"),
    ]
    assert len(persist_batch(db_session, rows, outcomes)) == 2
    assert list(db_session.scalars(select(NewsArticle.source_id).order_by(NewsArticle.id))) == [
        "L",
        "R",
    ]
    assert outcomes["a"] == {"same_id": 1, "failed": 1, "written": 2}
    assert outcomes["b"] == {"cross_source_url": 1}


def test_failed_batch_has_no_side_effects(db_session, monkeypatch, hooks):
    bad = database.SessionLocal()
    monkeypatch.setattr(database, "SessionLocal", lambda: bad)
    sums, stats = {}, {}
    rows = [article("L"), article("R")]
    with monkeypatch.context() as m:
        m.setattr(bad, "commit", Mock(side_effect=RuntimeError))
        with pytest.raises(RuntimeError):
            jobs._write_to_db(rows, by_source=sums, outcomes=stats)
    assert not sums and stats == {"a": {"rollback": 2}}
    assert not db_session.scalar(select(NewsArticle.id))
    assert not hooks.mock_calls
    assert jobs._write_to_db(rows) == 2
    assert jobs._write_to_db(rows) == 0


def test_missing_readback_cannot_reach_hooks(db_session, monkeypatch, hooks):
    import sqlalchemy as sa

    def drop_after_commit(db):
        with db.get_bind().begin() as connection:
            connection.execute(sa.delete(NewsArticle).where(NewsArticle.source_id == "gone"))

    with monkeypatch.context() as m:
        session = database.SessionLocal()
        sa.event.listen(
            session,
            "after_commit",
            lambda s: None if s.in_nested_transaction() else drop_after_commit(s),
        )
        m.setattr(database, "SessionLocal", lambda: session)
        counts = {}
        assert jobs._write_to_db([article("L"), article("gone")], outcomes=counts) == 1
        assert counts == {"a": {"written": 1, "unverified": 1}}
        hooks.fetch.assert_called_once_with([db_session.scalar(select(NewsArticle.id))])


class Cache(dict):
    def exists(self, *keys):
        return any(key in self for key in keys)

    def set(self, key, value, ex):
        self[key] = ex


@pytest.mark.parametrize("region", ["cn", "us"])
def test_real_batch_entrypoint_reports_sources_and_backoff(region, monkeypatch, db_session, hooks):
    cache = Cache()
    monkeypatch.setattr(redis_client, "get_redis_client", lambda: cache)
    batch, cls = (
        (ai_cn_batch.AI_CN_BATCHES, ai_cn_batch.AiCnBatchCrawler)
        if region == "cn"
        else (ai_us_batch.AI_US_BATCHES, ai_us_batch.AiUsBatchCrawler)
    )
    keys = ["alpha", "beta", "refused", "rate", "next", "malformed", "quiet", "no-date", "future"]
    monkeypatch.setitem(
        batch,
        "a",
        [
            (k, k, "https://" + ("rate" if k == "next" else k) + ".example.org/rss", "us", "en")
            for k in keys
        ],
    )

    def handler(request):
        host = request.url.host.split(".")[0]
        if host == "refused":
            return httpx.Response(403)
        if host == "rate":
            return httpx.Response(429, headers={"retry-after": "8300"})
        if host == "malformed":
            return httpx.Response(200, text="<bad")
        def entry(day, slug):
            stamp = f"<pubDate>{day}</pubDate>" if day else ""
            return f"<item><title>A</title><link>https://example.org/{slug}</link>{stamp}</item>"

        item = entry("2021-11-08T10:30:00+08:00", "shared")
        if host == "quiet":
            item = ""
        elif host == "no-date":
            item = entry(None, "missing") + entry("bad-date", "invalid")
        elif host == "future":
            item = entry("2099-01-01T01:00:00Z", "scheduled")
        elif host == "alpha":
            item += entry(None, "missing") + entry("2099-01-01T01:00:00Z", "later")
        return httpx.Response(200, text="<rss><channel>" + item + "</channel></rss>")

    original = cls.__init__

    def init(self, key, **kwargs):
        original(
            self,
            key,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            delay_seconds=0,
            **kwargs,
        )

    monkeypatch.setattr(cls, "__init__", init)
    run = getattr(jobs, f"run_ai_{region}_a_crawl")
    result = run()
    assert result["written"] == 1
    first = db_session.scalar(select(ETLLog))
    assert first.status == "partial" and first.records_count == 1
    outcomes = first.extra_data["feed_outcomes"]
    assert outcomes["alpha"]["written"] == outcomes["beta"]["cross_source_url"] == 1
    assert [outcomes[k]["status"] for k in keys[2:]] == [
        "http_403",
        "http_429",
        "cooldown",
        "invalid_xml",
        "empty",
        "unverified_time",
        "unverified_time",
    ]
    assert outcomes["no-date"]["diagnostics"]["undated"] == 2
    assert outcomes["future"]["diagnostics"]["future"] == 1
    assert outcomes["alpha"]["diagnostics"]["future"] == 1
    assert outcomes["alpha"]["diagnostics"]["undated"] == 1
    assert outcomes["alpha"]["candidates"] == 1
    saved = db_session.scalars(select(NewsArticle)).one()
    assert saved.published_at.replace(tzinfo=UTC) == datetime(2021, 11, 8, 2, 30, tzinfo=UTC)
    assert cache["news:discovery:v1:host:rate.example.org"] == 8300
    repeat = run()
    assert repeat["written"] == 0
    assert repeat["feed_outcomes"]["alpha"]["same_id"] == 1
    assert repeat["deferred"] == 3


def test_ai_restart_does_not_create_extra_poll(monkeypatch, db_session):
    monkeypatch.setattr(
        scheduler, "SessionLocal", database_session := sessionmaker(bind=db_session.get_bind())
    )
    now = datetime.now(UTC)
    ids = [job_id for job_id, _, _ in jobs.AI_CN_BATCH_JOBS + jobs.AI_US_BATCH_JOBS]
    with database_session.begin() as db:
        db.add_all([ETLLog(job_name=key, status="failed", start_time=now) for key in ids])
    assert len(ids) == 14 and set(scheduler._rss_last_starts(set(ids), now)) == set(ids)
