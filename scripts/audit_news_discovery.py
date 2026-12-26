"""Read the last poll per source and independently count published link records.

Run python -m scripts.audit_news_discovery in the backend environment.
No requests to publishers, models or notification services. No article content.
"""

import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.services.news._model_loader import NewsArticle as N
from app.services.news.discovery import catalog

DIAGNOSTICS = (
    "older",
    "future",
    "undated",
    "missing_fields",
    "missing_author",
    "origin_mismatch",
    "too_long",
    "duplicate_url",
    "not_checked",
    "sampled",
    "empty_feed",
    "invalid_xml",
    "unsupported_feed",
    "oversized",
    "recovered_xml",
)


def audit(session, now: datetime) -> dict:
    """Use aware time for feed checks and naive UTC for stored publication time."""
    if now.tzinfo is None:
        raise ValueError("an aware timestamp is required")
    now = now.astimezone(UTC)
    feeds = catalog()
    desks = {row["source"]: row["desk"] for row in feeds}
    outcomes, diagnostics = Counter(), Counter()
    pending = stale = observed = 0
    for row in feeds:
        last = row.get("last")
        if not last:
            pending += 1
            continue
        age = now - datetime.fromisoformat(last["at"]).astimezone(UTC)
        if not timedelta(0) <= age <= timedelta(minutes=90):
            stale += 1
            continue
        result = last["result"]
        outcomes[result if re.fullmatch(r"[a-zA-Z0-9_]{1,48}", result) else "unknown"] += 1
        counts = last.get("diagnostics")
        if isinstance(counts, dict):
            observed += 1
            for key in DIAGNOSTICS:
                if type(counts.get(key)) is int and counts[key] > 0:
                    diagnostics[key] += counts[key]

    end = now.replace(tzinfo=None)
    by_desk, by_language = Counter(), Counter()
    sources = set()
    records = Counter()
    query = (
        select(
            N.source,
            N.language,
            func.count(),
            func.count(func.nullif(func.trim(N.title_zh), "")),
            func.count(N.importance),
            func.count(N.body),
            func.count(N.full_content),
        )
        .where(N.source.in_(desks.keys()), N.published_at.between(end - timedelta(hours=24), end))
        .group_by(N.source, N.language)
    )
    for source, language, n, cached, rated, body, full in session.execute(query):
        sources.add(source)
        by_desk[desks[source]] += n
        bucket = language if re.fullmatch(r"[a-z]{2,3}(-[a-z]{2,4})?", language or "") else "und"
        by_language[bucket] += n
        records.update(articles=n, titles_cached=cached, rated=rated, body=body, full_content=full)
    return {
        "utc": now.isoformat(),
        "enabled": len(feeds),
        "no_record": pending,
        "outside_90m": stale,
        "latest_poll_within_90m": outcomes,
        "with_diagnostics": observed,
        "counts": diagnostics,
        "published_24h": {
            "sources": len(sources),
            "desk": by_desk,
            "language": by_language,
            **{
                k: records[k]
                for k in ("articles", "titles_cached", "rated", "body", "full_content")
            },
        },
    }


if __name__ == "__main__":
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '8s'"))
        print(json.dumps(audit(db, datetime.now(UTC)), sort_keys=True))
