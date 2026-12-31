"""APScheduler jobs for the sentiment LLM pipeline.

Register with the existing ``app.core.scheduler.scheduler`` instance
via ``init_sentiment_jobs(scheduler)`` — called from ``init_scheduler``.

Cadence
-------

  every 30s  -  process up to 100 unprocessed articles (batch mode)
  every 5m   -  low-latency ingest of new articles from the last 5 min
  every 30m  -  retail aggregation for the top-50 hot symbols
  every 1h   -  cache hit-rate + cost snapshot (logged, not persisted)

We do **not** restart or replace the existing ``init_scheduler``; we
add jobs to the same APScheduler instance.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import desc
from sqlalchemy.orm import aliased

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client, redis_lock
from app.models.research import SentimentData
from app.services.llm import trial
from app.services.news.acceptance import admitted
from app.services.news.evidence import PIPELINES, trusted_sentiment
from app.services.news.sentiment import LLMPipelineMonitor, SentimentPipeline
from app.services.news.sentiment.cache import SentimentCache
from app.services.news.world_feeds import LINK_ONLY_SOURCES

logger = logging.getLogger(__name__)

_LOCK_BATCH = "sentiment_batch"
_LOCK_RETAIL = "sentiment_retail_agg"


# ---------------------------------------------------------------------------
# Job callbacks (sync wrappers around async pipeline)
# ---------------------------------------------------------------------------


def _run_async(coro):
    """Bridge sync APScheduler callback -> async pipeline."""
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    if loop.is_running():
        # We're inside a running loop (e.g. in tests with pytest-asyncio).
        # Schedule the coroutine and return; APScheduler will still
        # tick again on the next interval.
        return asyncio.ensure_future(coro)
    return loop.run_until_complete(coro)


def run_sentiment_batch(limit: int = 100) -> int:
    """Process unprocessed articles in batch mode."""
    if trial.enabled():
        return 0
    with redis_lock(_LOCK_BATCH, expire_seconds=600) as acquired:
        if not acquired:
            logger.info("[SentimentBatch] Skipped: lock in use")
            return 0

        db = SessionLocal()
        try:
            # Pick latest non-pipeline rows that don't already have a
            # parallel LLM-pipeline row.  The unique fingerprint is
            # (url, source='llm_pipeline') — we filter on url.
            # 2026-08-08 循环/断点审计：此前的查询注释声称过滤但实际只有
            # source != 'llm_pipeline'，导致已成功处理的行每 30s 被无限重选
            # （成功后是 100 次 Redis GET/tick 的空转）。补上 NOT EXISTS。
            pipeline_alias = aliased(SentimentData)
            has_pipeline_row = (
                db.query(pipeline_alias.id)
                .filter(
                    pipeline_alias.source.in_(PIPELINES),
                    pipeline_alias.url == SentimentData.url,
                )
                .exists()
            )
            recent = (
                db.query(SentimentData)
                .filter(SentimentData.source.notin_(PIPELINES))
                .filter(~has_pipeline_row)
                .order_by(desc(SentimentData.ingested_at))
                .limit(limit)
                .all()
            )
            articles = [
                {
                    "url": r.url or f"sentiment:{r.id}",
                    "title": r.title or "",
                    "body": r.content or "",
                    "published_at": r.published_at,
                }
                for r in recent
                if r.url
            ]
            if not articles:
                return 0

            # Release the pooled connection pinned by the SELECT above
            # before the (potentially minutes-long) LLM batch phase;
            # the pipeline lazily re-acquires one per ``_persist`` commit.
            db.rollback()

            pipe = SentimentPipeline(db)

            async def _go():
                return await pipe.process_batch(articles, concurrency=10)

            results = _run_async(_go())
            ok = sum(1 for r in results if r.success)
            logger.info(
                "[SentimentBatch] processed=%d success=%d cache_hits=%d",
                len(results),
                ok,
                sum(1 for r in results if r.cache_hit),
            )
            return ok
        finally:
            db.close()


def run_sentiment_low_latency(window_minutes: int = 5) -> int:
    """Re-process anything ingested in the last ``window_minutes``."""
    if trial.enabled():
        return 0
    with redis_lock(f"{_LOCK_BATCH}_lowlat", expire_seconds=300) as acquired:
        if not acquired:
            return 0
        db = SessionLocal()
        try:
            cutoff = datetime.utcnow() - timedelta(minutes=window_minutes)
            recent = (
                db.query(SentimentData)
                .filter(SentimentData.ingested_at >= cutoff)
                .filter(SentimentData.source.notin_(PIPELINES))
                .order_by(desc(SentimentData.ingested_at))
                .limit(50)
                .all()
            )
            articles = [
                {
                    "url": r.url or f"sentiment:{r.id}",
                    "title": r.title or "",
                    "body": r.content or "",
                    "published_at": r.published_at,
                }
                for r in recent
                if r.url
            ]
            if not articles:
                return 0

            # Release the pooled connection pinned by the SELECT above
            # before the (potentially minutes-long) LLM batch phase;
            # the pipeline lazily re-acquires one per ``_persist`` commit.
            db.rollback()

            pipe = SentimentPipeline(db)

            async def _go():
                return await pipe.process_batch(articles, concurrency=5)

            results = _run_async(_go())
            return sum(1 for r in results if r.success)
        finally:
            db.close()


def _rating_text(row):
    """Use the best available lead at claim time; never revive rejected content."""
    title = (row.title or "").strip()
    from app.services.news.acceptance import usable

    full = (usable(row.full_content) or "").strip() if row.ai_cleanup_status != "failed" else ""
    excerpt = next(
        (t.strip() for t in map(usable, (row.body, row.summary)) if t and t.strip() not in ("", title)), ""
    )
    # Reject a title echo or a parser that only retained a prefix of the feed.
    if full and full != title and not (len(full) < len(excerpt) and excerpt.startswith(full)):
        return full
    return excerpt


def _claim_articles(db, limit: int, sources: list[str] | None):
    """Exclude the live queue from catch-up. Avoid charging again on failed persistence."""
    from app.services.news._model_loader import NewsArticle

    pending = db.query(NewsArticle).filter(
        NewsArticle.sentiment_processed_at.is_(None),
        NewsArticle.source.notin_(LINK_ONLY_SOURCES), admitted(NewsArticle),
    )
    if trial.workflows():
        pending = pending.filter(*trial.fresh_news(NewsArticle))
    order = (NewsArticle.published_at.desc(), NewsArticle.id.desc())
    if sources is not None:
        live = pending.with_entities(NewsArticle.id).order_by(*order).limit(60)
        pending = pending.filter(
            NewsArticle.source.in_(sources), ~NewsArticle.id.in_(live)
        )
    rows = pending.order_by(*order).limit(limit).all()
    articles = [
        {
            "id": row.id,
            "url": row.url or f"news:{row.id}",
            "title": row.title or "",
            "body": _rating_text(row),
            "published_at": row.published_at,
        }
        for row in rows
    ]
    db.rollback()  # Never hold the connection over Redis or provider I/O.
    if not articles:
        return []
    with get_redis_client().pipeline(transaction=False) as pipe:
        for article in articles:
            pipe.set(f"news:rating:claim:{article['id']}", "1", ex=900, nx=True)
        claimed = pipe.execute()
    return [item for item, granted in zip(articles, claimed, strict=True) if granted]


def _rate_pending(limit: int, sources: list[str] | None = None) -> int:
    if limit <= 0 or sources == [] or (trial.enabled() and sources is not None):
        return 0
    outcome = "error"
    try:
        with trial.scheduled("rating") as ready:
            if not ready:
                outcome = trial.deferral_reason()
                return 0
            written, outcome = _process_claims(min(limit, 1) if trial.enabled() else limit, sources)
            return written
    finally:
        if sources is None:
            trial.record_rating_tick(outcome)


def _process_claims(limit: int, sources: list[str] | None) -> tuple[int, str]:
    with redis_lock(f"{_LOCK_BATCH}_news", expire_seconds=600) as acquired:
        if not acquired:
            return 0, "rating_lock"
        with SessionLocal() as db:
            articles = _claim_articles(db, limit, sources)
            if not articles:
                return 0, "no_claim"
            pipe = SentimentPipeline(db)

            async def _go():
                return await asyncio.wait_for(
                    pipe.process_batch(articles, concurrency=2), timeout=540
                )

            results = _run_async(_go())
            ok = sum(1 for r in results if r.success)
            if trial.workflows():
                from app.services.news._model_loader import NewsArticle

                saved = db.query(NewsArticle.id).filter(
                    NewsArticle.id.in_([a["id"] for a in articles]),
                    NewsArticle.sentiment_processed_at.isnot(None),
                    NewsArticle.importance.between(1, 5),
                ).count()
                ok = min(saved, ok)
                trial.record_output("rating", len(articles), ok, sum(r.cache_hit for r in results))
            logger.info(
                "News rating queue=%s claimed=%d successful=%d cache_hits=%d",
                "live" if sources is None else "backfill",
                len(articles), ok, sum(1 for r in results if r.cache_hit),
            )
            return ok, "written" if ok else "unwritten"


def run_news_article_categorization(limit: int = 60, *, scheduled=False) -> int:
    # One optional sequential claim only after a successful write. Re-enter
    # all priority, lock, cooling and freshness checks; never replay a failure.
    start = datetime.now(UTC)
    saved = _rate_pending(limit)
    if not (scheduled and saved == 1 and limit >= 2 and trial.spaced_news()):
        return saved
    end = datetime.now(UTC)
    if (
        start.minute % 3 != 0
        and 10 <= start.second <= 13
        and end.replace(second=0, microsecond=0) == start.replace(second=0, microsecond=0)
        and end.second <= 17
    ):
        saved += _rate_pending(1)
    return saved


def run_source_sentiment_backfill(sources: list[str], limit: int = 500) -> int:
    """Only older articles. Keep the newest 60 for the interactive feed."""
    if not sources:
        return 0
    return _rate_pending(limit, sources)


# Chinese financial news sources that were added in 2026-07.  Used by the
# low-frequency backfill job and the CLI script.
_CHINESE_BACKFILL_SOURCES = [
    "wallstreetcn",
    "36kr",
    "huxiu",
    "jiemian",
    "caixin",
    "chinanews_finance",
    "stats_gov",
]


def run_retail_aggregation(top_n: int = 50) -> int:
    """Aggregate retail chatter for the top hot symbols.

    Retail comment gathering is a future Agent's job; this job is
    a no-op when no comments are present in any future
    ``retail_comment`` table.  Until then it just refreshes the
    hot-symbols zset from the watch-list so other consumers see it.
    """
    with redis_lock(_LOCK_RETAIL, expire_seconds=900) as acquired:
        if not acquired:
            return 0
        cache = SentimentCache()
        # For now, derive hot symbols from the most-mentioned instruments
        # in the last 24h.
        db = SessionLocal()
        try:
            cutoff = datetime.utcnow() - timedelta(hours=24)
            hot_rows = (
                db.query(SentimentData.instrument_code)
                .filter(trusted_sentiment())
                .filter(SentimentData.ingested_at >= cutoff)
                .filter(SentimentData.instrument_code.isnot(None))
                .group_by(SentimentData.instrument_code)
                # ORDER BY must reference a column in the GROUP BY or an
                # aggregate. ``SentimentData.id`` is neither when grouped by
                # ``instrument_code`` (PostgreSQL GroupingError). Sort by
                # ``instrument_code`` for stable, deterministic output.
                .order_by(SentimentData.instrument_code)
                .limit(top_n)
                .all()
            )
            for (sym,) in hot_rows:
                if not sym:
                    continue
                cache.add_hot_symbol(sym, 1)
            return len(hot_rows)
        finally:
            db.close()


def run_daily_cost_snapshot() -> dict:
    """Hourly summary log; nightly flush to DB at 00:05 Asia/Shanghai."""
    snap = LLMPipelineMonitor().daily_summary()
    logger.info(
        "[SentimentCost] day=%s calls=%d cost=%.4f hit_rate=%.2f",
        snap.get("date"),
        snap.get("total_calls", 0),
        snap.get("total_cost_usd", 0.0),
        snap.get("cache_hit_rate", 0.0),
    )
    return snap


def run_nightly_flush() -> dict:
    """00:05 local time — flush yesterday's counters to llm_usage_daily."""
    yesterday = date.today() - timedelta(days=1)
    snap = LLMPipelineMonitor().daily_summary(yesterday)
    logger.info(
        "[SentimentFlush] flushed day=%s cost=%.4f",
        snap.get("date"),
        snap.get("total_cost_usd", 0.0),
    )
    return snap


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def _rating_trigger(scheduler: BackgroundScheduler):
    """Keep the two minute jobs apart, including after interval startup jitter."""
    translation = scheduler.get_job("news_translate_multilingual_1m")
    if trial.workflows() and translation and isinstance(translation.trigger, CronTrigger):
        now = datetime.now(UTC)
        due = translation.trigger.get_next_fire_time(None, now)
        if due:
            # Translation currently starts at :37. Allow it 33 seconds, then
            # leave 27 seconds for rating. Do not run immediately on restart.
            return CronTrigger(
                second=(due.second + 33) % 60,
                start_date=now + timedelta(minutes=1),
                timezone="Asia/Shanghai",
            )
    return IntervalTrigger(minutes=1)


def init_sentiment_jobs(scheduler: BackgroundScheduler) -> None:
    """Register all sentiment-pipeline jobs on the given scheduler."""
    if trial.enabled():
        scheduler.add_job(
            trial.observe,
            trigger=IntervalTrigger(minutes=15),
            id="m3_usage_observer",
            name="M3 订阅水位（只读）",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    scheduler.add_job(
        run_sentiment_batch,
        trigger=IntervalTrigger(seconds=30),
        id="sentiment_batch_30s",
        name="情绪批量处理-30秒",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_sentiment_low_latency,
        trigger=IntervalTrigger(minutes=5),
        id="sentiment_low_latency_5m",
        name="情绪低延迟处理-5分钟",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_news_article_categorization,
        kwargs={"limit": 10, "scheduled": True},
        trigger=_rating_trigger(scheduler),
        id="news_article_categorization_1m",
        name="新闻事件分类-1分钟",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_retail_aggregation,
        trigger=IntervalTrigger(minutes=30),
        id="sentiment_retail_agg_30m",
        name="散户讨论聚合-30分钟",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_daily_cost_snapshot,
        trigger=IntervalTrigger(hours=1),
        id="sentiment_cost_snapshot_1h",
        name="情绪成本快照-1小时",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_nightly_flush,
        trigger=CronTrigger(hour=0, minute=5, timezone="Asia/Shanghai"),
        id="sentiment_nightly_flush",
        name="情绪成本日终落库-00:05",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        lambda: run_source_sentiment_backfill(_CHINESE_BACKFILL_SOURCES, limit=5),
        trigger=IntervalTrigger(hours=6),
        id="news_sentiment_backfill_6h",
        name="中文新闻情绪补跑-6小时",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info("[SentimentScheduler] jobs registered")
