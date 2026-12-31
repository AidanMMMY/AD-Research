"""Read-only 24-hour coverage and scheduled retrieval outcomes, by source.

Run python -m scripts.audit_article_gaps in the backend. An article field is
not proof of a complete original. Feed kinds identify the *initial* text only.
Scheduled counts are attempts by job start time, not distinct articles or
ingest-time requests. Older batches without source attribution remain separate.
"""

import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.etl import ETLLog
from app.services.news._model_loader import NewsArticle as N
from app.services.news.content_fetcher import _MAX_FULLTEXT_ATTEMPTS
from app.services.news.world_feeds import LINK_ONLY_SOURCES

_METRICS = (
    "processed",
    "stored",
    "origin_denied",
    "origin_limited",
    "origin_challenge",
    "origin_network",
    "origin_http_error",
    "origin_empty",
    "origin_html",
    "origin_html_unstored",
    "local_empty",
    "local_short_or_junk",
    "local_candidate",
    "local_stored",
    "body_probe_candidate",
    "body_probe_absent",
    "body_probe_skipped",
    "body_probe_restricted",
    "body_probe_unusable",
    "body_probe_mismatch",
    "body_probe_error",
    "candidates_seen",
    "candidates_selected",
    "selected_beyond_first",
    "stored_beyond_first",
    "deferred_retry",
    "deferred_host",
    "deferred_pause",
)
_FEED = {"rss_encoded", "atom_content", "feed_summary", "feed_summary_recovered"}


def _source(key):
    return key if isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,50}", key) else "unknown"


def _counts(stats):
    return Counter({k: stats[k] for k in _METRICS if type(stats.get(k)) is int and stats[k] >= 0})


def _rates(stats):
    processed = stats.get("processed", 0)
    return {
        **stats,
        "stored_per_processed": round(stats.get("stored", 0) / processed, 4) if processed else None,
    }


def audit(session, now: datetime) -> dict:
    now = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    start = now - timedelta(hours=24)

    def present(column):
        return func.length(func.trim(func.coalesce(column, ""))) > 0

    # Return only flags and a fixed-vocabulary field to Python. Text stays in SQL.
    query = (
        select(
            N.source,
            N.full_content.is_(None).label("missing"),
            present(N.full_content).label("has_full"),
            N.full_content_fetched_at.is_not(None).label("dated"),
            N.ai_cleanup_status,
            N.fulltext_attempts,
            present(N.body).label("has_intro"),
            present(N.body_html).label("has_html"),
            N.engagement["feed_text_kind"].as_string().label("kind"),
        )
        .where(N.published_at.between(start.replace(tzinfo=None), now.replace(tzinfo=None)))
        .execution_options(yield_per=500)
    )
    coverage = defaultdict(Counter)
    index = Counter()
    for row in session.execute(query):
        source = _source(row.source)
        if row.source in LINK_ONLY_SOURCES:
            index[source] += 1
            continue
        bucket = coverage[source]
        bucket["articles"] += 1
        if row.kind in _FEED:
            bucket[row.kind] += 1
        if row.has_full and row.ai_cleanup_status != "failed":
            bucket["dated_field" if row.dated else "undated_field"] += 1
            if not row.dated and row.kind in _FEED:
                bucket["undated_" + row.kind] += 1
            continue
        bucket["gap"] += 1
        if row.has_intro:
            bucket["gap_with_body"] += 1
        if row.has_html:
            bucket["gap_with_html"] += 1
        if not row.missing:
            bucket["blank_or_failed_nonnull"] += 1
        elif (row.fulltext_attempts or 0) >= _MAX_FULLTEXT_ATTEMPTS:
            bucket["capped"] += 1
        elif row.fulltext_attempts:
            bucket["below_cap"] += 1
        else:
            bucket["zero_counter"] += 1

    scheduled = Counter()
    local_cohort = Counter()
    groups = defaultdict(Counter)
    batches = Counter()
    logs = select(ETLLog.extra_data).where(
        ETLLog.job_name == "news_full_content_10m",
        ETLLog.start_time.between(start, now),
        ETLLog.end_time.is_not(None),
    )
    for data in session.scalars(logs):
        details = data.get("per_source") if isinstance(data, dict) else None
        stats = details.get("scheduled") if isinstance(details, dict) else None
        if not isinstance(stats, dict) or "stored" not in stats or "processed" not in stats:
            batches["missing_metrics"] += 1
            continue
        counters = _counts(stats)
        scheduled.update({k: v for k, v in counters.items() if not k.startswith("local_")})
        if "candidates_seen" in counters:
            batches["with_candidate_window"] += 1
        if "body_probe_candidate" in counters:
            batches["with_body_probe"] += 1
        if "local_empty" in counters and "local_short_or_junk" in counters:
            local_cohort.update(counters)
            batches["with_local_diagnostics"] += 1
        batch = details.get("article_sources")
        if not isinstance(batch, dict):
            batches["no_source_breakdown"] += 1
            continue
        batches["with_source_breakdown"] += 1
        for key, values in batch.items():
            if isinstance(values, dict):
                groups[_source(key)].update(_counts(values))

    totals = Counter()
    for counts in coverage.values():
        totals.update(counts)
    return {
        "utc": now.isoformat(),
        "hours": 24,
        "index_only": sum(index.values()),
        "index_only_sources": len(index),
        "coverage": dict(totals),
        "batches": dict(batches),
        "scheduled": _rates(scheduled),
        "scheduled_with_local_diagnostics": _rates(local_cohort) if local_cohort else None,
        "by_source": {
            name: {
                "coverage": dict(coverage[name]),
                "scheduled": _rates(groups[name]) if name in groups else None,
            }
            for name in sorted(set(coverage) | set(groups), key=lambda k: (-coverage[k]["gap"], k))
        },
    }


if __name__ == "__main__":
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout = '6s'"))
        print(json.dumps(audit(session, datetime.now(UTC))))
