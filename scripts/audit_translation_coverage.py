"""Read-only coverage by publication time. No model, source, or email calls.

Run with python -m scripts.audit_translation_coverage in the backend environment.
Only aggregate counts are printed. Text caches can be translated excerpts.
"""

import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.services.news._model_loader import NewsArticle as N
from app.services.news.translation_service import _CHINESE_LANGUAGE_CODES
from app.services.news.world_feeds import LINK_ONLY_SOURCES

WINDOWS = (1, 6, 24)
FIELDS = (
    "articles", "titles_cached", "index_only", "text_available", "text_cached",
    "text_older_than_full", "without_text", "attempts_exhausted",
    "usable_full_field", "body_only", "summary_only", "full_with_current_cache",
    "full_cache_time_unknown", "failed_full_field",
)


def audit(session, now: datetime) -> dict:
    """Pass a naive UTC instant as used by news_article.published_at."""
    if now.tzinfo is not None:
        now = now.astimezone(UTC).replace(tzinfo=None)

    def present(column):
        return func.length(func.trim(func.coalesce(column, ""))) > 0

    language = func.lower(func.trim(func.coalesce(N.language, "und")))
    query = select(
        N.published_at, language.label("lang"), N.source.in_(LINK_ONLY_SOURCES).label("index_only"),
        present(N.title_zh).label("title_cached"), present(N.translated_zh).label("cached"),
        present(N.full_content).label("has_full"), present(N.body).label("has_body"),
        present(N.summary).label("has_summary"), N.ai_cleanup_status, N.translation_attempts,
        N.full_content_fetched_at, N.translation_generated_at,
    ).where(
        N.published_at.between(now - timedelta(hours=24), now),
        language.not_in(_CHINESE_LANGUAGE_CODES),
    ).execution_options(yield_per=500)
    totals = {h: Counter(dict.fromkeys(FIELDS, 0)) for h in WINDOWS}
    by_language = defaultdict(lambda: Counter(dict.fromkeys(FIELDS, 0)))
    for r in session.execute(query):
        bucket = r.lang if re.fullmatch(r"[a-z]{2,3}(?:-[a-z]{2,4})?", r.lang) else "und"
        flags = ["articles"]
        if r.title_cached:
            flags.append("titles_cached")
        if (r.translation_attempts or 0) >= 5:
            flags.append("attempts_exhausted")
        full = r.has_full and r.ai_cleanup_status != "failed"
        if r.index_only:
            flags.append("index_only")
        elif full or r.has_body or r.has_summary:
            flags.append("text_available")
            flags.append("usable_full_field" if full else "body_only" if r.has_body else "summary_only")
            if r.cached:
                flags.append("text_cached")
                if full:
                    if not r.full_content_fetched_at or not r.translation_generated_at:
                        flags.append("full_cache_time_unknown")
                    elif r.full_content_fetched_at > r.translation_generated_at:
                        flags.append("text_older_than_full")
                    else:
                        flags.append("full_with_current_cache")
        else:
            flags.append("without_text")
        if r.has_full and r.ai_cleanup_status == "failed" and not r.index_only:
            flags.append("failed_full_field")
        by_language[bucket].update(flags)
        for hours in WINDOWS:
            if r.published_at >= now - timedelta(hours=hours):
                totals[hours].update(flags)
    return {"utc": now.isoformat() + "Z", "hours": totals, "language_24h": dict(by_language)}


if __name__ == "__main__":
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout = '10s'"))
        print(json.dumps(audit(session, datetime.now(UTC)), sort_keys=True))
