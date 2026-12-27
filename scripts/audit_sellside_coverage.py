"""Run python -m scripts.audit_sellside_coverage against a read-only snapshot.

Count directory arrivals, same-day guide candidates and reconstructible metadata
for the last 30 completed morning windows. Never retrieve report text or links.
This does not establish what a previous edition actually read or published.
"""

import json
from collections import Counter
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.etl import ETLLog
from app.models.research_report import ResearchReport as Report
from app.services.digest.collector import SHANGHAI, DigestDataCollector
from app.services.research_report_service import _MAX_SUMMARY_ATTEMPTS

DAY = timedelta(days=1)


def _utc(stamp: datetime) -> datetime:
    # SQLite drops the timezone from UTC fixtures.
    return stamp.astimezone(UTC) if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _last_collection(db, now: datetime) -> dict | None:
    entry = db.execute(
        select(ETLLog.end_time, ETLLog.status, ETLLog.records_count, ETLLog.extra_data)
        .where(ETLLog.job_name == "research_reports_daily", ETLLog.end_time <= now)
        .order_by(ETLLog.end_time.desc(), ETLLog.id.desc())
        .limit(1)
    ).first()
    if entry is None:
        return None
    stats = entry.extra_data.get("symbols") if isinstance(entry.extra_data, dict) else None
    result = {
        "end_utc": _utc(entry.end_time).isoformat(),
        "status": entry.status if entry.status in ("success", "partial", "failed") else "other",
        "upserts": entry.records_count,
    }
    for field in ("attempted", "failed", "empty"):
        value = stats.get(field) if isinstance(stats, dict) else None
        result[field] = value if type(value) is int and value >= 0 else None
    return result


def audit(db, now: datetime) -> dict:
    """Use the current snapshot only. A report can touch two adjacent issue dates."""
    if now.tzinfo is None:
        raise ValueError("An offset-aware observation time is required")
    now = now.astimezone(UTC)
    today = now.astimezone(SHANGHAI).date()
    midnight = datetime.combine(today, time.min, SHANGHAI).astimezone(UTC)
    last = today if DigestDataCollector.compute_window(today)[1] <= now else today - DAY
    windows = {}
    for j in range(30):
        start, end = DigestDataCollector.compute_window(last - j * DAY)
        windows[end.date()] = (start.date(), end.astimezone(UTC))
    counts = Counter(hits=0, first_seen_late=0, version_late=0, eligible=0)
    hits, covered = set(), set()
    candidates = Counter(guided=0, blank=0, pending=0, exhausted=0)
    blank = func.coalesce(Report.summary, "")
    for char in ("\n", "\r", "\t", "　", "\u00a0"):
        blank = func.replace(blank, char, "")
    query = select(
        Report.publish_date,
        Report.created_at,
        Report.fetched_at,
        Report.summary_attempts,
        Report.summary.is_(None).label("missing"),
        (func.trim(blank) == "").label("blank"),
    ).where(Report.publish_date.between(min(w[0] for w in windows.values()), today))
    for row in db.execute(query.execution_options(yield_per=250)):
        created, fetched = _utc(row.created_at), _utc(row.fetched_at)
        if row.publish_date == today:
            if not row.missing:
                candidates["blank" if row.blank else "guided"] += 1
            elif row.summary_attempts < _MAX_SUMMARY_ATTEMPTS:
                candidates["pending"] += 1
            else:
                candidates["exhausted"] += 1
        for day in (row.publish_date, row.publish_date + DAY):
            if day not in windows or windows[day][0] > row.publish_date:
                continue
            hits.add(day)
            counts["hits"] += 1
            cutoff = windows[day][1]
            if created >= cutoff:
                counts["first_seen_late"] += 1
            elif fetched >= cutoff:
                counts["version_late"] += 1
            else:
                counts["eligible"] += 1
                covered.add(day)
    arrivals = db.execute(
        select(
            func.count(Report.id),
            func.count(Report.id).filter(Report.publish_date == today),
        ).where(Report.created_at.between(midnight, now))
    ).one()
    latest = db.scalar(select(func.max(Report.publish_date)).where(Report.publish_date <= today))
    return {
        "observed_utc": now.isoformat(),
        "shanghai_day": today.isoformat(),
        "latest_publish_day": latest.isoformat() if latest else None,
        "last_completed_collection": _last_collection(db, now),
        "first_seen_today": {"rows": arrivals[0], "published_today": arrivals[1]},
        "published_today": dict(candidates),
        "last_30_mornings": {
            "through": last.isoformat(),
            "days_with_hits": len(hits),
            "days_with_eligible": len(covered),
            **counts,
        },
    }


if __name__ == "__main__":
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout = '5s'"))
        print(json.dumps(audit(session, datetime.now(UTC)), sort_keys=True))
