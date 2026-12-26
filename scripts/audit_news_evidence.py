"""Bounded read-only check after deploying the US news evidence gates.

Run from the project root with python -m scripts.audit_news_evidence.
Output contains no article text, titles, URLs, tokens or user data.
"""

import argparse
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.research import SentimentData
from app.services.news._model_loader import NewsArticle, NewsArticleSymbol
from app.services.news.evidence import trusted_link, trusted_sentiment


def audit(db, article_id: int, limit: int) -> dict:
    a = NewsArticle
    link = NewsArticleSymbol
    now = datetime.now(UTC).replace(tzinfo=None)
    window = (
        select(a.id)
        .where(a.published_at.between(now - timedelta(hours=24), now))
        .order_by(a.published_at.desc(), a.id.desc())
        .limit(limit)
    )
    result = {"as_of_utc": now.isoformat() + "Z", "article_id": article_id}
    for key, ids in (("article", [article_id]), ("latest_24h", window)):
        query = select(
            func.count(),
            func.count().filter(trusted_link()),
            func.count(func.distinct(link.article_id)).filter(~trusted_link()),
        ).where(link.article_id.in_(ids), link.symbol.endswith(".US"))
        count, trusted, affected = db.execute(query).one()
        result[key] = {
            "articles": db.scalar(select(func.count()).select_from(a).where(a.id.in_(ids))),
            "us_links": count,
            "retained": trusted,
            "quarantined": count - trusted,
            "affected_articles": affected,
        }
    result["sample_limit"] = limit
    if result["article"]["articles"]:
        signals = select(
            SentimentData.source, func.count(), func.count().filter(trusted_sentiment())
        ).where(
            SentimentData.url == select(a.url).where(a.id == article_id).scalar_subquery(),
            SentimentData.instrument_code.endswith(".US"),
        ).group_by(SentimentData.source)
        result["us_sentiment_same_url"] = [
            {"source": source, "rows": n, "retained": retained}
            for source, n, retained in db.execute(signals)
        ]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--article-id", type=int, default=9558373)
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()
    if not 1 <= args.limit <= 2000 or args.article_id < 1:
        parser.error("Expected a positive article ID and sample limit between 1 and 2000")
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout = '6s'"))
        print(json.dumps(audit(session, args.article_id, args.limit), ensure_ascii=False))
