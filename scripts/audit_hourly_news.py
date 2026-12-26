"""Run python -m scripts.audit_hourly_news for recent batch cadence and opt-in links.

ETL starts measure scheduler activity. Feed observations and stored articles
are separate evidence. Never contact publishers or print content/error text.
"""

import json
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.etl import ETLLog
from app.services.news._model_loader import NewsArticle as N
from app.services.news.sources.global_rss_batch import GLOBAL_RSS_BATCHES
from app.services.news.world_feeds import DESK_FEEDS, WORLD_FEEDS, feed_enabled


def _utc(stamp):
    return stamp.astimezone(UTC) if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _observation(data, source):
    feeds = data.get("feed_outcomes") if isinstance(data, dict) else None
    item = feeds.get(source) if isinstance(feeds, dict) else None
    if not isinstance(item, dict):
        return None
    status = item.get("status")
    if not isinstance(status, str) or not re.fullmatch(
        r"empty|candidates|no_match|cooldown|oversized|invalid_xml|unsupported_feed|timeout|error|http_[1-5][0-9]{2}",
        status,
    ):
        return None
    return {
        "status": status,
        **{
            k: item[k]
            for k in ("candidates", "written")
            if type(item.get(k)) is int and item[k] >= 0
        },
    }


def audit(db, now):
    if now.utcoffset() is None:
        raise ValueError("expected an aware cutoff")
    now = now.astimezone(UTC)
    start = now - timedelta(hours=24)
    by_job = {f"news_global_rss_{k}_60m": k for k in GLOBAL_RSS_BATCHES}
    sources = {
        "global_" + row[0]: (batch, feed_enabled(row[0]))
        for batch, feeds in GLOBAL_RSS_BATCHES.items()
        for row in feeds
        if row in WORLD_FEEDS or row in DESK_FEEDS.values()
    }
    starts = {key: [] for key in by_job.values()}
    latest = {}
    for job, stamp, data in db.execute(
        select(ETLLog.job_name, ETLLog.start_time, ETLLog.extra_data)
        .where(ETLLog.job_name.in_(by_job), ETLLog.start_time >= start, ETLLog.start_time < now)
        .order_by(ETLLog.start_time, ETLLog.id)
    ):
        key = by_job[job]
        starts[key].append(_utc(stamp))
        latest[key] = data
    batches = {}
    for key, times in starts.items():
        batches[key] = {
            "starts": len(times),
            "last_start_utc": times[-1].isoformat() if times else None,
            "gaps_under_hour": sum(
                b - a < timedelta(hours=1) for a, b in zip(times, times[1:], strict=False)
            ),
        }
    stored = {
        source: (count, cached)
        for source, count, cached in db.execute(
            select(N.source, func.count(), func.count(func.nullif(func.trim(N.title_zh), "")))
            .where(
                N.source.in_(sources),
                N.fetched_at >= start.replace(tzinfo=None),
                N.fetched_at < now.replace(tzinfo=None),
            )
            .group_by(N.source)
        )
    }
    feeds = {}
    for source, (key, enabled) in sources.items():
        n, cached = stored.get(source, (0, 0))
        feeds[source] = {
            "batch": key,
            "enabled": enabled,
            "stored_24h": n,
            "translated_titles": cached,
            "last_batch_observation": _observation(latest.get(key), source),
        }
    return {"as_of_utc": now.isoformat(), "batches_24h": batches, "feeds": feeds}


if __name__ == "__main__":
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout='6s'"))
        print(json.dumps(audit(session, datetime.now(UTC)), sort_keys=True))
