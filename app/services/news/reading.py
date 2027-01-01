"""Bounded reading desk from stored article summaries. No provider / crawler calls."""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.news._model_loader import NewsArticle
from app.services.news.reading_evidence import bound, summarized
from app.services.news.summary_quality import usable_summary


def reading_desk(db: Session, now: datetime | None = None) -> dict:
    end = (now or datetime.now(UTC)).astimezone(UTC)
    start = end - timedelta(hours=24)
    a = NewsArticle
    candidates = db.execute(
        select(
            a.id,
            a.source,
            a.published_at,
            a.title,
            a.title_zh,
            a.summary_zh,
            a.event_category,
            a.importance,
            a.language,
        )
        .where(
            a.published_at.between(start.replace(tzinfo=None), end.replace(tzinfo=None)),
            summarized(a), bound(a, "rating_input_sha256"),
            a.summary_zh.is_not(None),
        )
        .order_by(a.published_at.desc(), a.id.desc())
        .limit(301)
    ).all()
    seen = set()
    items = []
    for row in candidates[:300]:
        summary = usable_summary(
            row.summary_zh, source=row.source, title=row.title, title_zh=row.title_zh
        )
        headline = re.sub(r"\s+", "", row.title or "").casefold()
        if not headline or not summary or headline in seen:
            continue
        seen.add(headline)
        items.append(
            {
                **row._mapping,
                "published_at": row.published_at.replace(tzinfo=UTC).isoformat(),
                "summary_zh": summary,
            }
        )
    return {
        "items": items,
        "limited": len(candidates) > 300,
        "start": start.isoformat(),
        "end": end.isoformat(),
    }
