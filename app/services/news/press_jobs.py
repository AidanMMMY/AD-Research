"""Low-frequency public checks, disjoint article and sampling receipts."""

import os
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.models.etl import ETLLog
from app.services.news._model_loader import NewsArticle as A
from app.services.news.press_sampling import PAPERS, PublicReader, sample
from app.services.news.scheduler_jobs import _record_etl, _write_to_db
from app.services.news.sources.isd_releases import FEED, SOURCE, collect

ISD_JOB = "news_isd_releases_30m"
PRESS_JOB = "news_provincial_probe"
SH = ZoneInfo("Asia/Shanghai")


def recent(db, job, since):
    return db.scalars(
        select(ETLLog.extra_data)
        .where(ETLLog.job_name == job, ETLLog.end_time >= since)
        .order_by(ETLLog.end_time.desc())
        .limit(24)
    )


@_record_etl(ISD_JOB, fail_soft=True)
def poll_isd():
    if os.getenv("NEWS_ISD_RELEASES") == "0":
        return {"skipped": True, "skip_reason": "disabled"}
    now = datetime.now(UTC)
    deferred = set()
    with SessionLocal() as db:
        for data in recent(db, ISD_JOB, now - timedelta(hours=6)):
            old = (data or {}).get("press", {})
            if old.get("access") or old.get("policy"):
                return {"skipped": True, "skip_reason": "publisher_pause"}
            deferred.update(old.get("held_ids", []))

    def known(ids):
        with SessionLocal() as db:
            return set(
                db.scalars(select(A.source_id).where(A.source == SOURCE, A.source_id.in_(ids)))
            )

    rows, stats = collect(
        known, now=now, deferred=deferred, read=PublicReader(FEED, get_redis_client())
    )
    outcomes = {}
    written = _write_to_db(rows, outcomes=outcomes)
    failures = sum(
        n for k, n in outcomes.get(SOURCE, {}).items() if k in {"failed", "invalid", "unverified"}
    )
    if failures:
        stats["write_failed"] = failures
    errors = sum(
        n
        for k, n in stats.items()
        if k
        not in {
            "thin",
            "time",
            "mixed",
            "incomplete_filter",
            "existing",
            "candidates",
            "checked",
            "held_ids",
            "deferred",
            "identity_repeat",
        }
    )
    return {"fetched": len(rows), "written": written, "press": stats, "problems": errors}


@_record_etl(PRESS_JOB, fail_soft=True)
def poll_papers():
    if os.getenv("NEWS_PROVINCIAL_PROBE") == "0":
        return {"skipped": True, "skip_reason": "disabled"}
    today = datetime.now(SH).date()
    with SessionLocal() as db:
        done = {
            name
            for data in recent(db, PRESS_JOB, datetime.now(UTC) - timedelta(hours=24))
            for name, result in (data or {}).get("press", {}).items()
            if result.get("issue") == today.isoformat()
        }
    todo = [name for name in PAPERS if name not in done][:2]
    if not todo:
        return {"skipped": True, "skip_reason": "issue_checked"}
    receipts = {
        name: sample(name, today, read=PublicReader(PAPERS[name][0], get_redis_client()))
        for name in todo
    }
    bad = sum(r["state"] != "bounded" for r in receipts.values())
    return {"press": receipts, "written": 0, "fetched": len(todo) - bad, "problems": bad}
