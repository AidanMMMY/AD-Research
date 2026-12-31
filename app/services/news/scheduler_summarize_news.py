"""AI summary drain pipeline for news articles (方向 D, 2026-07-29).

Entry point:

* :func:`run_summarize_pending` — 10-minute APScheduler drain job
  (``news_summarize_10m``) that picks articles with
  ``summary_zh IS NULL AND importance >= news_summary_min_importance``
  (default 3) and generates a one-sentence Chinese summary via
  :class:`NewsSummaryService`, highest-importance / newest first.

Local slot deferrals skip the run. Generation failures, unusable
output and processing errors are reported separately from no work.

Only rows at/above ``news_summary_min_importance`` (default 3) are
summarized — the summary is a feed-scanning aid for notable news, and
gating keeps the LLM spend proportional to what users actually read
(see the cost note on ``news_summary_batch_size`` in ``app/config.py``).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy import and_, func, or_, select

from app.services.llm import trial
from app.services.news.world_feeds import LINK_ONLY_SOURCES

logger = logging.getLogger(__name__)


def has_summary_input(article):
    """Share the input predicate between the drain and read-only coverage audit."""
    title = func.trim(article.title)

    def distinct_text(column):
        return and_(func.trim(column) != "", func.trim(column) != title)

    return and_(
        title != "",
        or_(
            distinct_text(article.summary),
            distinct_text(article.body),
            and_(
                func.coalesce(article.ai_cleanup_status, "") != "failed",
                distinct_text(article.full_content),
            ),
        ),
    )


def _pending_summary_ids(db, limit: int) -> list[int]:
    """Ids of unsummarized articles at/above the importance gate.

    Importance-desc then newest-first so the headlines that matter get
    a digest line first; the drain job then walks backwards into the
    archive one batch per tick.

    Poison-queue guard (2026-08-17): rows whose summary keeps failing
    increment ``summary_attempts`` and leave the window at
    ``_MAX_SUMMARY_ATTEMPTS``, so a transient LLM outage window can no
    longer pin a batch of unlucky rows at the top of the selection
    forever. The daily ``news_attempts_daily_reset`` job zeroes capped
    rows so they re-enter the pool without a manual reset.
    """
    from app.config import get_settings
    from app.services.news._model_loader import NewsArticle
    from app.services.news.acceptance import admitted
    from app.services.news.summary_service import _MAX_SUMMARY_ATTEMPTS

    stmt = (
        select(NewsArticle.id)
        .where(
            NewsArticle.summary_zh.is_(None), admitted(NewsArticle),
            NewsArticle.duplicate_of.is_(None),
            NewsArticle.source.not_in(LINK_ONLY_SOURCES),
            # A headline-only item must not take the subscription's single slot.
            has_summary_input(NewsArticle),
            NewsArticle.importance.isnot(None),
            NewsArticle.importance >= get_settings().news_summary_min_importance,
            NewsArticle.summary_attempts < _MAX_SUMMARY_ATTEMPTS,
        )
        .order_by(
            NewsArticle.importance.desc(), NewsArticle.published_at.desc(), NewsArticle.id.desc()
        )
        .limit(limit)
    )
    if trial.workflows():
        stmt = stmt.where(*trial.fresh_news(NewsArticle))
    return list(db.execute(stmt).scalars().all())


def run_summarize_pending(batch_size: int | None = None) -> dict[str, Any]:
    """APScheduler drain job: summarize a batch of pending articles.

    Returns an ETLLog-friendly dict (``written`` = rows that got a new
    summary). When the LLM provider is not configured the whole batch is
    reported as ``skipped`` without touching any row — the same
    fail-safe contract as the translation drain.
    """
    from app.config import get_settings
    from app.core.database import SessionLocal
    from app.services.llm import get_llm_provider
    from app.services.news.summary_service import NewsSummaryService

    settings = get_settings()
    limit = 1 if trial.enabled() else (batch_size or settings.news_summary_batch_size)

    # Up-front provider gate: no point selecting rows we cannot process.
    provider = get_llm_provider()
    if not provider.is_available:
        logger.info("news summarize drain skipped: LLM provider unavailable")
        return {"fetched": 0, "written": 0, "skipped": 0, "reason": "provider_unavailable"}

    db = SessionLocal()
    try:
        ids = _pending_summary_ids(db, limit)
    finally:
        db.close()

    if not ids:
        return {"fetched": 0, "written": 0, "skipped": 0}

    stats = {
        "written": 0,
        "skipped": 0,
        "model_failure": 0,
        "invalid_summary": 0,
        "processing_error": 0,
    }
    started = time.monotonic()
    # Generous budget: the drain tick is allowed to finish its batch.
    # ``max_instances=1`` on the APScheduler registration prevents
    # overlap when a tick runs long.
    budget = 600

    db = SessionLocal()
    try:
        service = NewsSummaryService(db)
        for article_id in ids:
            if time.monotonic() - started > budget:
                break
            try:
                result = service.summarize(article_id)
                if result.get("skipped"):
                    stats["skipped"] += 1
                    if result.get("reason") == "llm_failed":
                        stats["model_failure"] += 1
                    elif result.get("reason") == "invalid_summary":
                        stats["invalid_summary"] += 1
                else:
                    stats["written"] += 1
            except trial.SlotDeferred:
                raise
            except Exception as exc:  # pragma: no cover - defensive
                logger.info("auto-summarize failed for %s: %s", article_id, type(exc).__name__)
                db.rollback()
                stats["processing_error"] += 1
                stats["skipped"] += 1
    finally:
        db.close()

    if stats["written"] or stats["skipped"]:
        logger.info("news summarize drain: %s", stats)
    return {"fetched": len(ids), **stats}
