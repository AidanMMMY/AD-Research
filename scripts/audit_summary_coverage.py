"""Read-only rating and summary coverage by publication time. No external calls.

Run python -m scripts.audit_summary_coverage. The categories partition articles
within each window. Presence and syntax checks cannot establish factual accuracy.
"""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.config import get_settings
from app.core.database import SessionLocal
from app.services.news._model_loader import NewsArticle as N
from app.services.news.scheduler_summarize_news import has_summary_input
from app.services.news.summary_quality import usable_summary
from app.services.news.summary_service import _MAX_SUMMARY_ATTEMPTS
from app.services.news.world_feeds import LINK_ONLY_SOURCES

STATES = (
    "link_only",
    "duplicate",
    "no_valid_rating",
    "below_threshold",
    "no_input",
    "cache_rejected",
    "cache_usable",
    "attempts_exhausted",
    "missing",
)


def _state(r, minimum: int) -> str:
    if r.source in LINK_ONLY_SOURCES:
        return "link_only"
    if r.duplicate_of is not None:
        return "duplicate"
    if not r.sentiment_processed_at or not 1 <= (r.importance or 0) <= 5:
        return "no_valid_rating"
    if r.importance < minimum:
        return "below_threshold"
    if not r.has_input:
        return "no_input"
    if r.summary_zh is not None:
        valid = usable_summary(r.summary_zh, source=r.source, title=r.title, title_zh=r.title_zh)
        return "cache_usable" if valid else "cache_rejected"
    if (r.summary_attempts or 0) >= _MAX_SUMMARY_ATTEMPTS:
        return "attempts_exhausted"
    return "missing"


def audit(session, now: datetime) -> dict:
    if now.tzinfo:
        now = now.astimezone(UTC).replace(tzinfo=None)
    minimum = get_settings().news_summary_min_importance
    windows = {h: now - timedelta(hours=h) for h in (1, 5, 24)}
    totals = {h: Counter(dict.fromkeys(STATES, 0)) for h in windows}
    rows = (
        select(
            N.published_at,
            N.source,
            N.duplicate_of,
            N.sentiment_processed_at,
            N.importance,
            has_summary_input(N).label("has_input"),
            N.summary_attempts,
            N.summary_zh,
            N.title,
            N.title_zh,
        )
        .where(N.published_at.between(windows[24], now))
        .execution_options(yield_per=250)
    )
    for row in session.execute(rows):
        state = _state(row, minimum)
        for h, start in windows.items():
            if row.published_at >= start:
                totals[h][state] += 1
    return {"utc": now.isoformat() + "Z", "min_importance": minimum, "hours": totals}


if __name__ == "__main__":
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5s'"))
        print(json.dumps(audit(db, datetime.now(UTC)), sort_keys=True))
