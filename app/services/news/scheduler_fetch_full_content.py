"""Scheduled job to fetch full content for news articles.

Runs after the Xueqiu crawler to fetch and clean article content
using the tiered pipeline in ``content_fetcher`` (local trafilatura →
Jina Reader → LLM fallback).

M22-3 (2026-07-05) observability: every fetch now records the
AI-cleanup outcome (``ai_cleanup_status``) on the row. The scheduler
also aggregates a per-run breakdown so the ops dashboard can answer
"how many of yesterday's fetches were actually cleaned by the LLM?"
without scanning the whole ``news_article`` table.

2026-07-21: ingestion-time fetching. ``_write_to_db`` in
``scheduler_jobs`` calls :func:`fetch_full_content_for_ids` right after
persisting new rows (bounded by ``news_content_ingest_time_budget_sec``)
so the detail page usually has a body the moment an article appears.
This 10-minute job drains whatever the inline pass could not finish
(backlog, failures worth retrying, sources with their own persist path).
"""

import logging
import os
import re
import time
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.etl_log_helper import record_etl
from app.services.news import origin_pause
from app.services.news._model_loader import NewsArticle
from app.services.news.acceptance import admitted
from app.services.news.source_reading import eligible_for_page_fetch
from app.services.news.world_feeds import LINK_ONLY_SOURCES

logger = logging.getLogger(__name__)

# How many articles to process per run. Raised 10 → 50 (2026-07-21):
# the local trafilatura tier has no external rate limit, so draining
# the backlog faster is cheap.
BATCH_SIZE = 50

# Maximum content length to store
MAX_CONTENT_CHARS = 10000

_ZERO_STATS = {
    "processed": 0,
    "stored": 0,
    "success": 0,
    "failed": 0,
    "ai_cleaned": 0,
    "ai_skipped": 0,
    "ai_failed": 0,
    "origin_network": 0,
    "origin_denied": 0,
    "origin_challenge": 0,
    "origin_limited": 0,
    "origin_http_error": 0,
    "origin_empty": 0,
    "origin_html": 0,
    "origin_html_unstored": 0,
    "access_uncertain": 0,
    "publisher_flash_stored": 0,
    "publisher_prose_stored": 0,
    "local_empty": 0,
    "local_short_or_junk": 0,
    "local_candidate": 0,
    "local_stored": 0,
    "local_stored_with_dateline": 0,
    "body_probe_candidate": 0,
    "body_probe_absent": 0,
    "body_probe_skipped": 0,
    "body_probe_restricted": 0,
    "body_probe_unusable": 0,
    "body_probe_mismatch": 0,
    "body_probe_error": 0,
    "candidates_seen": 0,
    "candidates_selected": 0,
    "selected_beyond_first": 0,
    "stored_beyond_first": 0,
    "deferred_retry": 0,
    "deferred_access_retry": 0,
    "deferred_host": 0,
    "deferred_pause": 0,
}


_host = origin_pause.host


def _fetch_batch(db, articles, *, deadline=None, pace=False, source_counts=None, beyond_first=()) -> dict[str, int]:
    """Fetch full content for ``articles``; return per-run stats."""
    from app.services.news.content_fetcher import ContentFetcher
    from app.services.news.newsroom import desk

    fetcher = ContentFetcher(db, observe_body_markers=source_counts is not None)
    stats = dict(_ZERO_STATS)
    halted = set()
    bucket = None

    def count(name, delta=1):
        stats[name] += delta
        if bucket is not None:
            bucket[name] += delta

    for article in articles:
        if deadline is not None and time.monotonic() >= deadline:
            break
        if source_counts is not None:
            source = article.source or ""
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,50}", source):
                source = "unknown"
            bucket = source_counts.setdefault(source, Counter())
        host = _host(article.url) if pace or origin_pause.enabled() else ""
        if host in halted:
            count("deferred_host")
            continue
        count("processed")
        try:
            key = article.id
            with desk.working("fetching", [key]):
                result = fetcher.fetch(key, force=True)
            outcome = fetcher.origin_outcome
            if outcome == "origin_paused":
                count("processed", -1)
                count("deferred_pause")
                if host:
                    halted.add(host)
                continue
            if isinstance(outcome, str) and outcome.startswith("origin_") and outcome in stats:
                count(outcome)
                if host and outcome in ("origin_limited", "origin_denied", "origin_challenge"):
                    halted.add(host)
            local = getattr(fetcher, "local_result", None)
            if local in ("local_empty", "local_short_or_junk", "local_candidate"):
                count(local)
            if getattr(fetcher, "access_uncertain", False) is True:
                count("access_uncertain")
            probe = getattr(fetcher, "body_probe", None)
            if isinstance(probe, str) and probe.startswith("body_probe_") and probe in stats:
                count(probe)
            if result.success and getattr(result, "persisted", False) is True:
                section = getattr(fetcher, "publisher_section", None)
                if section in ("publisher_flash", "publisher_prose"):
                    count(f"{section}_stored")
                elif local == "local_candidate":
                    count("local_stored")
                    if getattr(fetcher, "kept_lead", False) is True:
                        count("local_stored_with_dateline")
                count("stored")
                if key in beyond_first:
                    count("stored_beyond_first")
                desk.committed("stored", [key])
            elif outcome == "origin_html":
                count("origin_html_unstored")
            if result.success:
                count("success")
                logger.info(
                    f"Fetched full content for article {article.id}: " f"{article.title[:30]}"
                )
            else:
                count("failed")
                logger.warning(f"Failed to fetch article {article.id}: {result.error}")
            # Tally the AI-cleanup outcome regardless of fetch
            # success — a "skipped" fetch is still a data point the
            # dashboard wants to see.
            status = result.ai_cleanup_status
            if status == "cleaned":
                count("ai_cleaned")
            elif status == "skipped":
                count("ai_skipped")
            elif status == "failed":
                count("ai_failed")
        except Exception as e:
            count("failed")
            logger.warning(f"Error fetching article {article.id}: {e}")

    logger.info(
        f"Full content fetch complete: {stats['success']} success, "
        f"{stats['failed']} failed (ai_cleaned={stats['ai_cleaned']}, "
        f"ai_skipped={stats['ai_skipped']}, ai_failed={stats['ai_failed']})"
    )
    return stats


def fetch_full_content_for_ids(
    article_ids: Iterable[int],
    *,
    time_budget_sec: int | None = None,
) -> dict[str, int]:
    """Fetch full content for freshly-ingested articles (ingest-time hook).

    Called by ``scheduler_jobs._write_to_db`` right after new rows are
    committed. Bounded by ``time_budget_sec`` (default:
    ``settings.news_content_ingest_time_budget_sec``) so a slow source
    page cannot stall the crawl tick; whatever is left over is drained
    by the 10-minute scheduler job.
    """
    from app.config import get_settings
    from app.services.news.content_fetcher import _MAX_FULLTEXT_ATTEMPTS

    settings = get_settings()
    if not settings.news_content_fetch_on_ingest:
        return dict(_ZERO_STATS)
    if time_budget_sec is None:
        time_budget_sec = settings.news_content_ingest_time_budget_sec

    ids = list(dict.fromkeys(article_ids))  # de-dup, keep order
    if not ids or time_budget_sec <= 0:
        return dict(_ZERO_STATS)

    db = SessionLocal()
    try:
        articles = (
            db.execute(
                select(NewsArticle)
                .where(NewsArticle.id.in_(ids))
                .where(NewsArticle.full_content.is_(None))
                .where(NewsArticle.source.notin_(LINK_ONLY_SOURCES), admitted(NewsArticle), eligible_for_page_fetch())
                .where(NewsArticle.url.isnot(None))
                .where(NewsArticle.fulltext_attempts < _MAX_FULLTEXT_ATTEMPTS)
            )
            .scalars()
            .all()
        )
        if not articles:
            return dict(_ZERO_STATS)

        # Check elapsed time between real downloads, not while building a list.
        return _fetch_batch(db, articles, deadline=time.monotonic() + time_budget_sec)
    except Exception as exc:  # noqa: BLE001 - never break the crawl tick
        logger.warning("ingest-time content fetch failed: %s", exc)
        return dict(_ZERO_STATS)
    finally:
        db.close()


@record_etl("news_full_content_10m")
def run_scheduled_fetch():
    stats = run_fetch_full_content()
    result = {
        "written": stats["stored"],
        "per_source": {
            "scheduled": {k: stats[k] for k in _ZERO_STATS},
            # Excludes candidates filtered before selection. Never store URLs or article text.
            "article_sources": stats.get("article_sources", {}),
        },
    }
    if not stats["processed"]:
        reason = "empty_queue"
        if stats["deferred_pause"]:
            reason = "origin_pause"
        elif stats["deferred_retry"]:
            reason = "retry_backoff"
        elif stats["candidates_seen"]:
            reason = "no_eligible_candidate"
        result.update(skipped=True, skip_reason=reason)
    elif not stats["stored"]:
        result["error"] = "no_content_persisted"
    elif stats["stored"] < stats["processed"]:
        result["partial_reason"] = "incomplete_content"
    return result


def _paced_ids(rows, now, stats=None, *, counts=None, limit=None):
    """Prefer untried URLs. Space failures even after the daily counter reset."""
    fresh, retries = [], []
    for key, url, attempts, last, *receipt in rows:
        if last is not None:
            if last.tzinfo is None:
                last = last.replace(tzinfo=UTC)
            delay = (30, 60, 120, 240)[min(3, max(0, attempts - 1))]
            uncertain = bool(receipt and receipt[0] == "access_uncertain")
            if uncertain:
                # A publisher restriction may concern a related article.
                # Allow one later recheck, never an immediate retry storm.
                delay = 360 if attempts <= 1 else 1440
            if last + timedelta(minutes=delay) > now:
                if stats is not None:
                    stats["deferred_retry"] += 1
                    if uncertain:
                        stats["deferred_access_retry"] += 1
                continue
        (retries if attempts or last else fresh).append((key, _host(url)))
    selected = []
    if counts is None:
        counts = Counter()
    if limit is None:
        limit = BATCH_SIZE
    paused = origin_pause.paused(host for _, host in fresh + retries)
    for key, host in fresh + retries:
        if host in paused:
            if stats is not None:
                stats["deferred_pause"] += 1
            continue
        if not host or counts[host] >= 4:
            continue
        selected.append(key)
        counts[host] += 1
        if len(selected) >= limit:
            break
    return selected


def _select_paced(db, candidates, now, stats):
    """Read narrow, ordered windows on one snapshot. Never page by a moving OFFSET."""
    window = BATCH_SIZE * 10
    windows = 1 if os.getenv("NEWS_FULLTEXT_LOOKAHEAD", "1") == "0" else 4
    selected, beyond_first = [], set()
    counts = Counter()
    stmt = candidates.limit(window * windows).execution_options(yield_per=window)
    result = db.execute(stmt)
    try:
        for index, rows in enumerate(result.partitions(window)):
            stats["candidates_seen"] += len(rows)
            ids = _paced_ids(rows, now, stats, counts=counts, limit=BATCH_SIZE - len(selected))
            selected.extend(ids)
            if index:
                beyond_first.update(ids)
            if len(selected) >= BATCH_SIZE:
                break
    finally:
        result.close()
    stats["candidates_selected"] = len(selected)
    stats["selected_beyond_first"] = len(beyond_first)
    return selected, beyond_first


def run_fetch_full_content():
    """Fetch full content for articles that don't have it yet."""
    from app.services.news.content_fetcher import _MAX_FULLTEXT_ATTEMPTS

    db = SessionLocal()
    try:
        # Find articles without full_content, preferring recent ones.
        # Poison-queue guard (2026-08-17): rows whose fetch keeps failing
        # increment ``fulltext_attempts`` and leave the newest-first
        # window at the cap, so a handful of anti-bot / dead-URL rows can
        # no longer consume every batch. The daily
        # ``news_attempts_daily_reset`` job zeroes capped rows so a
        # transient outage (e.g. Jina 402 window) self-heals.
        stmt = (
            select(NewsArticle)
            .where(NewsArticle.full_content.is_(None))
            .where(NewsArticle.source.notin_(LINK_ONLY_SOURCES), admitted(NewsArticle), eligible_for_page_fetch())
            .where(NewsArticle.url.isnot(None))
            .where(NewsArticle.fulltext_attempts < _MAX_FULLTEXT_ATTEMPTS)
            .order_by(NewsArticle.published_at.desc())
            .limit(BATCH_SIZE)
        )
        paced = os.getenv("NEWS_PACED_FULLTEXT", "1") == "1"
        beyond_first = set()
        if paced:
            now = datetime.now(UTC)
            n = NewsArticle
            # Bound both the publication window and the number of rows examined.
            # Do not load hundreds of bodies or drain the historical backlog.
            candidates = stmt.with_only_columns(
                n.id, n.url, n.fulltext_attempts, n.ai_cleaned_at,
                n.engagement["reading_check"]["result"].as_string(),
            ).where(n.published_at.between(
                (now - timedelta(days=1)).replace(tzinfo=None), now.replace(tzinfo=None)
            )).where(n.duplicate_of.is_(None)).order_by(None).order_by(
                # Apply first-attempt priority before LIMIT. Otherwise backed-off
                # recent failures can hide untouched stories for the whole day.
                (n.fulltext_attempts == 0).desc(), n.ai_cleaned_at.is_(None).desc(),
                n.published_at.desc(), n.id.desc(),
            )
            skipped = dict(_ZERO_STATS)
            ids, beyond_first = _select_paced(db, candidates, now, skipped)
            if not ids:
                return skipped
            by_id = {row.id: row for row in db.scalars(stmt.where(n.id.in_(ids)))}
            articles = [by_id[key] for key in ids if key in by_id]
        else:
            articles = db.execute(stmt).scalars().all()

        if not articles:
            logger.info("No articles need full content fetch")
            return dict(_ZERO_STATS)

        counts = {}
        stats = _fetch_batch(
            db, list(articles), pace=paced, source_counts=counts, beyond_first=beyond_first
        )
        stats["article_sources"] = counts
        if paced:
            for key, value in skipped.items():
                if value:
                    stats[key] += value
        return stats

    finally:
        db.close()
