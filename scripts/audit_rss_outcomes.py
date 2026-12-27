"""Read-only per-feed evidence: python -m scripts.audit_rss_outcomes --hours 3.

Attribute polls by batch start. A sampled entry may occur in multiple polls.
Candidates and inserts are ETL row counts, never a count of unique stories.
No article payload, publisher URL, exception or unvalidated diagnostic is exported.
"""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.models.etl import ETLLog
from app.services.news.sources.global_rss_batch import GLOBAL_RSS_BATCHES
from app.services.news.world_feeds import LINK_ONLY_SOURCES, feed_enabled
from scripts.audit_hourly_news import _observation, _utc

_REJECTIONS = (
    "older",
    "future",
    "origin_mismatch",
    "missing_fields",
    "undated",
    "missing_author",
    "too_long",
    "duplicate_url",
    "not_checked",
)
_DIAGNOSTICS = (
    *_REJECTIONS,
    "sampled",
    "recovered_xml",
    "invalid_xml",
    "empty_feed",
    "unsupported_feed",
    "oversized",
)


def _diagnostics(raw):
    if not isinstance(raw, dict):
        return {}
    counts = {key: raw[key] for key in _DIAGNOSTICS if key in raw}
    if any(type(n) is not int or n < 0 for n in counts.values()):
        return {}
    if sum(counts.get(key, 0) for key in _REJECTIONS) > counts.get("sampled", 0):
        return {}
    return counts


def _summarize(source, records):
    outcomes = Counter()
    no_match = Counter()
    diagnostics = Counter()
    candidates = written = paired = no_insert = missing = 0
    latest = None
    last_at = None
    for stamp, data in records:
        item = _observation(data, source)
        if item is None:
            missing += 1
            continue
        latest = item["status"]
        last_at = stamp.isoformat()
        outcomes[latest] += 1
        counts = _diagnostics(data["feed_outcomes"][source].get("diagnostics"))
        diagnostics.update(counts)
        if latest == "no_match":
            sampled = counts.get("sampled")
            if not sampled:
                no_match["unknown"] += 1
            elif counts.get("older") == sampled:
                no_match["older_only"] += 1
            else:
                no_match["other_or_mixed"] += 1
        found, added = item.get("candidates"), item.get("written")
        if (
            found is not None
            and added is not None
            and added <= found
            and (found > 0) == (latest == "candidates")
        ):
            paired += 1
            candidates += found
            written += added
            no_insert += int(found > 0 and added == 0)
    return {
        "outcomes": dict(outcomes),
        "latest": latest,
        "last_observed_start_utc": last_at,
        "missing": missing,
        "no_match": dict(no_match),
        "diagnostics": dict(diagnostics),
        "candidate_rows": candidates if paired else None,
        "written_rows": written if paired else None,
        "no_insert_polls": no_insert,
        "unknown_counts": len(records) - missing - paired,
    }


def audit(db, now, hours=3):
    if now.utcoffset() is None or type(hours) is not int or not 1 <= hours <= 24:
        raise ValueError("expected timezone-aware cutoff and 1 to 24 whole hours")
    now = now.astimezone(UTC)
    jobs = {f"news_global_rss_{key}_60m": key for key in GLOBAL_RSS_BATCHES}
    starts = {key: [] for key in jobs.values()}
    completed = {key: [] for key in jobs.values()}
    query = (
        select(
            ETLLog.job_name, ETLLog.start_time, ETLLog.end_time, ETLLog.status, ETLLog.extra_data
        )
        .where(
            ETLLog.job_name.in_(jobs),
            ETLLog.start_time >= now - timedelta(hours=hours),
            ETLLog.start_time < now,
        )
        .order_by(ETLLog.start_time, ETLLog.id)
    )
    for job, start, end, status, data in db.execute(query):
        key = jobs[job]
        stamp = _utc(start)
        starts[key].append(stamp)
        if status not in ("running", "pending") and end and stamp <= _utc(end) <= now:
            completed[key].append((stamp, data))

    batches, feeds = {}, {}
    for key, catalog in GLOBAL_RSS_BATCHES.items():
        times = starts[key]
        gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:], strict=False)]
        batches[key] = {
            "starts": len(times),
            "unfinished": len(times) - len(completed[key]),
            "gaps": len(gaps),
            "min_gap_seconds": min(gaps, default=None),
            "under_hour": sum(gap < 3600 for gap in gaps),
        }
        for slug, _, _, language, _ in catalog:
            source = "global_" + slug
            feeds[source] = {
                "batch": key,
                "language": language,
                "enabled_now": feed_enabled(slug),
                "link_only": source in LINK_ONLY_SOURCES,
                **_summarize(source, completed[key]),
            }
    return {"as_of_utc": now.isoformat(), "hours": hours, "batches": batches, "feeds": feeds}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=int, default=3, choices=range(1, 25))
    args = parser.parse_args()
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout='5s'"))
        print(json.dumps(audit(session, datetime.now(UTC), args.hours), sort_keys=True))
