"""Read frozen review and delivery counts without generating or dispatching.

python -m scripts.audit_opportunity_radar [week|month|quarter] [YYYY-MM-DD]
Only canonical keys and aggregate counts are emitted, never free-form content.
"""

import argparse
import json
from collections import Counter
from datetime import UTC, date, datetime

from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.digest import OpportunityEdition, ReportDelivery
from app.services.digest.radar import latest_cutoff
from app.services.digest.revisions import current_edition

PERIODS = ("week", "month", "quarter")
DELIVERY = {"pending", "retry", "accepted", "sending", "failed", "skipped", "uncertain"}
STATES = {"pending", "passed", "held", "restricted", "insufficient", "off"}


def review_counts(payload: dict) -> dict:
    topics = payload.get("topics") or []
    expected = [f"T{i + 1}" for i in range(len(topics))]
    expected.extend(f"P{i}" for i, p in enumerate(payload.get("lookback") or [], 1) if p.get("new"))
    if topics:
        expected.append("OVERVIEW")
    review = payload.get("review") or {}
    checks = review.get("checks") or []
    valid = [
        c
        for c in checks
        if isinstance(c, dict)
        and c.get("status") in ("pass", "unknown", "conflict")
        and all(isinstance(c.get(k), str) and c[k].strip() for k in ("quote", "finding", "reason"))
    ]
    models = review.get("models") or []
    trail = (
        bool(expected)
        and [c.get("key") for c in valid] == expected
        and review.get("total") == len(expected) == len(checks)
        and isinstance(models, list)
        and len(models) == 2
        and all(isinstance(m, str) and m.strip() for m in models)
        and models[0].strip().casefold() != models[1].strip().casefold()
    )
    counts = Counter(c["status"] for c in valid)
    state = review.get("status")
    keys = payload.get("overview_keys")
    days = payload.get("days")
    period_days = payload.get("calendar_days")
    return {
        "archive": bool(payload.get("archive")),
        "scanned": payload.get("scanned") if type(payload.get("scanned")) is int else None,
        "coverage_complete": (
            not payload.get("truncated")
            and not review.get("coverage_gap")
            and type(days) is int
            and type(period_days) is int
            and days == period_days > 0
        ),
        "topics": len(topics),
        "summary_present": bool((payload.get("summary") or "").strip()),
        "overview_scope_size": len(keys) if isinstance(keys, list) else None,
        "expected_checks": len(expected),
        "review_status": state if state in STATES else "unrecorded",
        "review_counts": dict(counts),
        "review_trail_complete": trail,
        "review_pass_confirmed": trail and state == "passed" and counts["pass"] == len(expected),
    }


def audit(db, period: str, cutoff: date) -> dict:
    if period not in PERIODS:
        raise ValueError("unsupported period")
    selected = current_edition(db, period, cutoff)
    statuses = db.execute(
        select(ReportDelivery.status, func.count())
        .where(ReportDelivery.period == period, ReportDelivery.cutoff == cutoff)
        .group_by(ReportDelivery.status)
    )
    delivery = Counter()
    for status, count in statuses:
        delivery[status if status in DELIVERY else "other"] += count
    result = {"period": period, "cutoff": cutoff.isoformat(), "delivery": dict(delivery)}
    for name in (period, period + "_v2"):
        row = db.get(OpportunityEdition, (name, cutoff))
        if row:
            result[name] = {**review_counts(row.payload), "selected": row is selected}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("period", choices=PERIODS, default="week", nargs="?")
    parser.add_argument("cutoff", type=date.fromisoformat, nargs="?")
    args = parser.parse_args()
    target = args.cutoff or latest_cutoff(datetime.now(UTC), args.period)
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5s'"))
        print(json.dumps(audit(db, args.period, target), sort_keys=True))
