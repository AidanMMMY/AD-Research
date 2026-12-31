"""Read-only archive gate observations. Do not take a lease, fetch a slice, or change counters."""

import json
from datetime import UTC, datetime, timedelta
from shutil import disk_usage

from sqlalchemy import BigInteger, cast, func, select, text

from app.scheduler_jobs import ashare_archive as gate
from app.services import ashare_archive as archive
from app.services.ashare_archive import CONTROL, Batch

GIB = 1024**3


def observations(db, client, now, free_bytes):
    if now.tzinfo is None:
        raise ValueError("timezone_required")
    now = now.astimezone(UTC)
    local = now.astimezone(gate._ZONE)
    row = db.execute(
        select(Batch.state, Batch.available, Batch.receipt).where(Batch.batch == CONTROL)
    ).one_or_none()
    if not row:
        return {"state": "inactive"}
    control = row.state
    usage = row.receipt
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    today = start.astimezone(UTC).isoformat()
    attempts = usage.get("runs", 0) if usage.get("day") == today else 0
    states = dict(
        db.execute(
            select(Batch.state, func.count()).where(Batch.batch != CONTROL).group_by(Batch.state)
        ).all()
    )
    done = states.get("done", 0)
    limit = 12 if done < 8 else 144
    totals = (
        db.execute(
            select(
                func.max(Batch.started).label("latest_start"),
                func.sum(Batch.attempts).label("lifetime_attempts"),
                *[
                    func.sum(cast(Batch.receipt[k].as_string(), BigInteger))
                    .filter(Batch.state.in_(("done", "partial")))
                    .label(k)
                    for k in ("bars", "history", "funds", "patches")
                ],
            ).where(Batch.batch != CONTROL)
        )
        .mappings()
        .one()
    )
    seen = totals["latest_start"]
    existing_db = archive._size(db)
    delta = existing_db - usage["database_bytes"]
    reservations = [
        key
        for lag in range(15)
        for key in gate.indicator_reservation._keys(local.date() - timedelta(days=lag))
    ]
    available = row.available if row.available.tzinfo else row.available.replace(tzinfo=UTC)
    recent = list(
        db.scalars(
            select(Batch.state)
            .where(Batch.started.is_not(None))
            .order_by(Batch.started.desc())
            .limit(5)
        )
    )
    blockers = {
        "outside_window": not any(a <= local.hour <= b for a, b in gate._WINDOWS),
        "paused": bool(client.exists("ashare_archive:pause")),
        "locked": bool(client.exists("lock:ashare_archive")),
        "primary": bool(client.exists(*gate._PRIMARY_LOCKS)),
        "indicator": bool(client.exists(*reservations)),
        "free_disk": free_bytes < 14 * GIB,
        "database_growth": delta >= 7 * GIB,
        "inactive": control not in ("active", "pilot"),
        "cooldown": available > now,
        "running": bool(states.get("running")),
        "review_required": recent == ["held"] * 5,
        "attempt_limit": attempts >= limit,
    }
    return {
        "observed": local.isoformat(),
        "state": control,
        "counts": states,
        "day_start_utc": today,
        "stored_day_start_utc": usage.get("day"),
        "today_claims": attempts,
        "current_ceiling": limit,
        "additional_done_to_144": max(0, 8 - done),
        "next_day_start_local": (start + timedelta(days=1)).isoformat(),
        "blockers_observed": [k for k, v in blockers.items() if v],
        "latest_claim_utc": seen.isoformat() if seen else None,
        "all_receipts": {k: int(v or 0) for k, v in totals.items() if k != "latest_start"},
        "database_bytes": existing_db,
        "growth_bytes": delta,
        "growth_headroom_bytes": 7 * GIB - delta,
        "free_disk_headroom_bytes": free_bytes - 14 * GIB,
    }


if __name__ == "__main__":
    with archive.SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='4s'"))
        with db.no_autoflush:
            print(
                json.dumps(
                    observations(
                        db, gate.get_redis_client(), datetime.now(UTC), disk_usage("/").free
                    )
                )
            )
