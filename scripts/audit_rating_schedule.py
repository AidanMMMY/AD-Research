"""Read-only replay of rating times against recorded waits and completed news jobs.

Run python -m scripts.audit_rating_schedule --compare-second 10 in the backend.
These are possible overlaps, not observed skips or projected writes. Never invoke jobs.
"""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.core.scheduler import get_scheduler_jobs
from app.models.etl import ETLLog
from app.services.llm import trial

RATING = "news_article_categorization_1m"
TRANSLATION = "news_translate_multilingual_1m"
SUMMARY = "news_summarize_10m"


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _overlaps(start, end, phase, pauses, jobs):
    if phase is None:
        return None
    counts = Counter(dict.fromkeys(("cooldown", "translation", "summary", "no_overlap_seen"), 0))
    for minute in range(start, end, 60):
        at = minute + phase
        if any(a <= at < b for a, b in pauses):
            counts["cooldown"] += 1
        elif any(a <= at < b for a, b in jobs[TRANSLATION]):
            counts["translation"] += 1
        elif any(a <= at < b for a, b in jobs[SUMMARY]):
            counts["summary"] += 1
        else:
            counts["no_overlap_seen"] += 1
    return counts


def audit(db, redis, schedule, now: datetime, compare_second: int) -> dict:
    """Use completed minutes only. Missing evidence is not proof the slot was free."""
    if not 0 <= compare_second < 60:
        raise ValueError("compare_second must be within a minute")
    end = _utc(now).replace(second=0, microsecond=0)
    start = end - timedelta(hours=3)
    phase = None
    for job in schedule:
        if job["id"] == RATING and job.get("next_run_time"):
            due = datetime.fromisoformat(job["next_run_time"])
            phase = due.second + due.microsecond / 1_000_000
            break

    rows = db.execute(
        select(ETLLog.job_name, ETLLog.start_time, ETLLog.end_time).where(
            ETLLog.job_name.in_((TRANSLATION, SUMMARY)),
            ETLLog.start_time >= start - timedelta(minutes=10),
            ETLLog.start_time < end,
            ETLLog.end_time > start,
            ETLLog.end_time <= _utc(now),
        )
    )
    jobs = {TRANSLATION: [], SUMMARY: []}
    for name, a, b in rows:
        if a <= b:
            jobs[name].append((_utc(a).timestamp(), _utc(b).timestamp()))

    # The gateway keeps only bounded metadata. Do not print individual events.
    raw = redis.lrange(trial.PREFIX + "events", 0, 14999)
    pauses = []
    events = []
    for event in map(json.loads, raw):
        finished, cooldown = event.get("finished"), event.get("cooldown")
        if type(finished) is int and type(cooldown) is int and cooldown > 0:
            pauses.append((finished, finished + cooldown))
        if event.get("kind") == "rating" and type(event.get("at")) is int:
            events.append(event["at"])

    result = {
        "until_utc_exclusive": end.isoformat(),
        "registered_second": phase,
        "comparison_second": compare_second,
        "event_rows": len(raw),
        "at_history_limit": len(raw) == 15000,
    }
    stop = int(end.timestamp())
    for hours in (1, 3):
        begin = stop - 3600 * hours
        result[f"{hours}h"] = {
            "minutes": hours * 60,
            "translation_minutes_seen": len(
                {int(a // 60) for a, _ in jobs[TRANSLATION] if begin <= a < stop}
            ),
            "rating_calls": sum(begin <= at < stop for at in events),
            "registered": _overlaps(begin, stop, phase, pauses, jobs),
            "comparison": _overlaps(begin, stop, compare_second, pauses, jobs),
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare-second", type=int, choices=range(60), required=True)
    args = parser.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5s'"))
        print(
            json.dumps(
                audit(
                    db,
                    get_redis_client(),
                    get_scheduler_jobs(),
                    datetime.now(UTC),
                    args.compare_second,
                ),
                sort_keys=True,
            )
        )
