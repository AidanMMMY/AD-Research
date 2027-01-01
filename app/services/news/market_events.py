"""Bounded event feed for the global market screen; public article fields only."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.services.news._model_loader import NewsArticle
from app.services.news.reading_evidence import rated

CATEGORIES = ("geopolitics", "central_bank", "election", "trade_war", "sanction")


def market_events(db: Session, now: datetime | None = None) -> dict:
    end = (now or datetime.now(UTC)).astimezone(UTC)
    start = end - timedelta(days=7)
    a = NewsArticle
    # News timestamps are stored as naive UTC. Avoid counting the full filtered
    # archive and loading article bodies, symbol links and translations.
    query = (
        select(
            a.id,
            a.title,
            a.title_zh,
            a.source,
            a.market,
            a.published_at,
            a.event_category,
            a.importance,
            func.substr(a.body, 1, 240).label("body"),
        )
        .where(
            a.published_at.between(start.replace(tzinfo=None), end.replace(tzinfo=None)),
            rated(a), a.importance.between(4, 5),
            a.event_category.in_(CATEGORIES),
            a.duplicate_of.is_(None),
            func.trim(a.title) != "",
        )
        .order_by(a.published_at.desc(), a.id.desc())
        .limit(4)
    )
    items = []
    for row in db.execute(query).mappings():
        item = dict(row)
        item["published_at"] = row.published_at.replace(tzinfo=UTC).isoformat()
        items.append(item)
    return {"from_date": start.isoformat(), "as_of": end.isoformat(), "items": items}
