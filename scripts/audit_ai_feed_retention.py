"""Compare the latest poll for each AI feed with rows still in the DB.

Run in the backend with: python -m scripts.audit_ai_feed_retention 2026-12-30T21:00+08:00
No requests, credentials or article content. A time-window match can include
concurrent writes, so this is a second check, not proof of per-row attribution.
"""

import json
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.etl import ETLLog
from app.services.news._model_loader import NewsArticle
from app.services.news.sources.ai_cn_batch import AI_CN_BATCH_JOBS, AI_CN_BATCHES
from app.services.news.sources.ai_us_batch import AI_US_BATCH_JOBS, AI_US_BATCHES


def compare(db, since):
    groups = {
        job: [r[0] for r in batches[key]]
        for jobs, batches in (
            (AI_CN_BATCH_JOBS, AI_CN_BATCHES),
            (AI_US_BATCH_JOBS, AI_US_BATCHES),
        )
        for job, _, key in jobs
    }
    polls = db.scalars(
        select(ETLLog)
        .where(ETLLog.start_time >= since, ETLLog.job_name.in_(groups))
        .order_by(ETLLog.start_time)
    )
    chosen = {row.job_name: row for row in polls}
    results = {}
    for job, sources in groups.items():
        row = chosen.get(job)
        if not row or not row.end_time:
            results[job] = {"status": "pending" if not row else row.status}
            continue
        # PostgreSQL stores news_article.fetched_at as naive UTC, unlike ETL timestamps.
        start, end = (
            d.astimezone(UTC).replace(tzinfo=None) for d in (row.start_time, row.end_time)
        )
        records = dict(
            db.execute(
                select(NewsArticle.source, func.count())
                .where(NewsArticle.source.in_(sources), NewsArticle.fetched_at.between(start, end))
                .group_by(NewsArticle.source)
            ).all()
        )
        observed = (row.extra_data or {}).get("feed_outcomes", {})
        checks = {}
        total = Counter()
        for source in sources:
            report = observed.get(source, {})
            counts = {
                key: report.get(key, 0)
                for key in (
                    "candidates",
                    "written",
                    "same_id",
                    "same_url",
                    "cross_source_url",
                    "dedup",
                    "invalid",
                    "failed",
                    "rollback",
                    "unverified",
                )
            }
            actual = records.get(source, 0)
            total.update(counts)
            total["retained"] += actual
            accounted = sum(
                counts[k]
                for k in ("written", "dedup", "invalid", "failed", "rollback", "unverified")
            )
            checks[source] = {
                "status": report.get("status", "no_receipt"),
                "retained": actual,
                "matches": (actual == counts["written"] and accounted == counts["candidates"])
                if report
                else None,
                **(counts if report else {}),
            }
        results[job] = {
            "status": row.status,
            "utc": start.isoformat(),
            "by_source": checks,
            "counts": dict(total) if observed else {"retained": total["retained"]},
            "reported": row.records_count,
            "matches": (
                row.records_count == total["written"] and all(v["matches"] for v in checks.values())
            )
            if observed
            else None,
        }
    return results


if __name__ == "__main__":
    since = datetime.fromisoformat(sys.argv[1])
    if since.tzinfo is None or not timedelta(0) <= datetime.now(UTC) - since <= timedelta(days=1):
        raise SystemExit("Provide an explicit time zone and a start within the last day.")
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout = '8s'"))
        print(json.dumps(compare(session, since)))
