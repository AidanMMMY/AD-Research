"""Low-frequency public checks, disjoint article and sampling receipts."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client, redis_lock
from app.models.etl import ETLLog
from app.services.news import press_discovery, press_queue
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


def _probe(name, today):
    if name in press_discovery.ROOTS:
        return press_discovery.check(
            name, today, PublicReader(press_discovery.ROOTS[name], get_redis_client())
        )
    # Read the index only once. A second story is allowed for content issues only.
    read = lru_cache(maxsize=3)(PublicReader(PAPERS[name][0], get_redis_client()))
    first = sample(name, today, read=read)
    if first.get("links", 0) < 2 or first["state"] not in {
        "thin",
        "mixed",
        "continuation",
        "ending",
        "unmatched_text",
    }:
        return first
    second = sample(name, today, read=read, offset=1)
    return {**second, "first": first}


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
    todo = [name for name in (*PAPERS, *press_discovery.ROOTS) if name not in done][:2]
    if not todo:
        return {"skipped": True, "skip_reason": "issue_checked"}
    receipts = {name: _probe(name, today) for name in todo}
    bad = sum(r["state"] != "bounded" for r in receipts.values())
    return {"press": receipts, "written": 0, "fetched": len(todo) - bad, "problems": bad}


NEA_JOB = "news_nea_2h"


@_record_etl(NEA_JOB, fail_soft=True)
def poll_nea():
    from app.services.news.sources import nea

    if os.getenv("NEWS_NEA_RELEASES") == "0":
        return {"skipped": True, "skip_reason": "disabled"}
    now = datetime.now(UTC)
    deferred = set()
    with SessionLocal() as db:
        for data in recent(db, NEA_JOB, now - timedelta(hours=24)):
            old = (data or {}).get("press", {})
            if old.get("access") or old.get("policy"):
                return {"skipped": True, "skip_reason": "publisher_pause"}
            deferred.update(old.get("held", {}))

    def known(ids):
        with SessionLocal() as db:
            return set(
                db.scalars(select(A.source_id).where(A.source == nea.SOURCE, A.source_id.in_(ids)))
            )

    rows, stats = nea.collect(PublicReader(nea.ROOT, get_redis_client()), known, now, deferred)
    outcomes = {}
    written = _write_to_db(rows, outcomes=outcomes)
    failed = sum(
        n
        for k, n in outcomes.get(nea.SOURCE, {}).items()
        if k in {"invalid", "failed", "unverified"}
    )
    if failed:
        stats["write_failed"] = failed
    errors = sum(
        n
        for k, n in stats.items()
        if k not in {"existing", "deferred", "candidates", "checked", "held"}
    )
    return {"press": stats, "fetched": len(rows), "written": written, "problems": errors}


@_record_etl(press_queue.JOB, fail_soft=True)
def _run_intake():
    now = datetime.now(UTC)
    with SessionLocal() as db:
        todo = press_queue.pending(press_queue.receipts(db, now), now)
    if not todo:
        return {"skipped": True, "skip_reason": "no_due_targets"}

    state = get_redis_client()
    today = now.astimezone(SH).date()

    def probe(name):
        front = press_queue.targets()[name][0]
        return press_queue.check(name, today, press_queue.DirectoryReader(front, state))

    with ThreadPoolExecutor(
        max_workers=press_queue.WORKERS, thread_name_prefix="press-check"
    ) as executor:
        results = dict(zip(todo, executor.map(probe, todo), strict=True))
    errors = sum(r["state"] in {"check_error", "unsafe"} for r in results.values())
    return {
        "press": results,
        "written": 0,
        "fetched": sum(bool(r.get("opened")) for r in results.values()),
        "problems": errors,
    }


def poll_intake():
    if os.getenv("NEWS_PROVINCIAL_PROBE") == "0" or os.getenv("NEWS_PRESS_INTAKE") == "0":
        return {"skipped": True, "skip_reason": "disabled"}
    # Lock until the ETL receipt is committed, including manual and scheduled overlap.
    with redis_lock(press_queue.JOB, expire_seconds=900) as acquired:
        if not acquired:
            return {"skipped": True, "skip_reason": "busy"}
        return _run_intake()


def poll_institution(source):
    """Only explicitly reviewed institutional channels, outside directory sampling."""
    from app.services.news.sources import institutional, uk_gov

    name, _ = institutional.SITES[source]
    channels = [key for key, (site, _) in institutional.SITES.items() if site == name]
    job = f"news_{source}_6h"

    @_record_etl(job, fail_soft=True)
    def run():
        if (
            os.getenv("NEWS_INSTITUTIONAL_RELEASES") == "0"
            or os.getenv(source.upper() + "_ENABLED") == "0"
        ):
            return {"skipped": True, "skip_reason": "disabled"}
        now = datetime.now(UTC)
        deferred = set()
        with SessionLocal() as db:
            # Same host, separate sections. A refusal pauses the whole publisher.
            for channel in channels:
                for data in recent(db, f"news_{channel}_6h", now - timedelta(hours=24)):
                    review = (data or {}).get("press", {})
                    if review.get("stop") in {"access", "policy", "restriction", "cooldown"}:
                        return {"skipped": True, "skip_reason": "publisher_pause"}
                    deferred.update(review.get("held", {}))

        def known(ids):
            with SessionLocal() as db:
                return set(
                    db.scalars(
                        select(A.source_id).where(A.source.in_(channels), A.source_id.in_(ids))
                    )
                )

        front = uk_gov.FEED if source == uk_gov.SOURCE else press_queue.targets()[name][0]
        rows, stats = institutional.collect(
            source, press_queue.DirectoryReader(front, get_redis_client()), known, now, deferred
        )
        if rows and source == uk_gov.SOURCE:
            with SessionLocal() as db:
                rows = uk_gov.without_repeats(db, rows, stats)
        outcomes = {}
        written = _write_to_db(rows, outcomes=outcomes)
        stats["outcomes"] = outcomes.get(source, {})
        failed = sum(
            n for k, n in stats["outcomes"].items() if k in {"failed", "invalid", "unverified"}
        )
        return {
            "press": stats,
            "written": written,
            "fetched": len(rows),
            "problems": failed + int("stop" in stats),
        }

    with redis_lock(press_queue.JOB, expire_seconds=900) as acquired:
        return run() if acquired else {"skipped": True, "skip_reason": "busy"}
