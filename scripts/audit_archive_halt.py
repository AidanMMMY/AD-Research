"""Read-only review of a leading gap that crosses two frozen A-share archive slices.

Checks the seam only. This does not authorize a splice or resolve any corporate action.
"""

import argparse
import hashlib
import json
import zlib
from collections import Counter
from datetime import date, timedelta

from sqlalchemy import text

from app.services import ashare_archive as archive

FEEDS = ("trade_cal", "suspend_d", "daily", "adj_factor", "daily_basic")


def _read(job, issuer):
    if not job.finished or job.state not in ("done", "partial") or not job.snapshot:
        raise ValueError("not_committed")
    data = zlib.decompress(job.snapshot)
    if hashlib.sha256(data).hexdigest() != job.sha256:
        raise ValueError("snapshot_digest")
    raw = json.loads(data)
    archive._identity(issuer, job, raw)
    archive.validate_prices(job.code, job.start, archive._end(job), raw)
    archive.validate_fund(job.code, job.start, archive._end(job), raw)
    return raw


def _part(raw, feed, start, end):
    key = "cal_date" if feed == "trade_cal" else "trade_date"
    return [r for r in raw[feed] if start <= date.fromisoformat(r[key]) <= end]


def _counts(rows):
    return Counter(json.dumps(r, sort_keys=True, allow_nan=False) for r in rows)


def audit_halt(db, left_key, right_key):
    left, right = (db.get(archive.Batch, key) for key in (left_key, right_key))
    if (
        not left
        or not right
        or left.code != right.code
        or not left.end
        or right.start != left.end + timedelta(days=1)
    ):
        raise ValueError("nonadjacent_slices")
    code = left.code
    first = archive._first(db, code)
    boundary = archive._end(left)
    if not first or not right.start <= boundary < first <= right.end:
        raise ValueError("anchor_outside_scope")
    issuer = db.get(archive.Instrument, code)
    older, newer = (_read(j, issuer) for j in (left, right))
    overlap = {}
    combined = {}
    for feed in FEEDS:
        rows = _part(older, feed, right.start, boundary)
        if _counts(rows) != _counts(_part(newer, feed, right.start, boundary)):
            raise ValueError(f"overlap_mismatch:{feed}")
        overlap[feed] = len(rows)
        combined[feed] = older[feed] + _part(newer, feed, boundary + timedelta(days=1), first)
    bars, checks = archive.validate_prices(code, left.start, first, combined)
    archive.validate_fund(code, left.start, first, combined)
    if len(bars) < 2 or bars[-1]["trade_date"] != first or bars[-2]["trade_date"] > left.end:
        raise ValueError("not_halt_only")
    previous, current = bars[-2:]
    existing = db.get(archive.Bar, (code, first))
    factor = db.get(archive.Factor, (code, first))
    if not existing or not archive._anchor(existing, current):
        raise ValueError("right_anchor_mismatch")
    if factor and factor.adj_factor != existing.adj_factor:
        raise ValueError("anchor_conflict")
    if archive.suspect(
        code,
        previous["trade_date"],
        first,
        previous["close"],
        current["close"],
        previous["adj_factor"],
        existing.adj_factor,
        current["pre_close"],
    ):
        raise ValueError("suspicious_seam")
    gap = _part(
        combined, "trade_cal", previous["trade_date"] + timedelta(days=1), first - timedelta(days=1)
    )
    sessions = sum(str(r["is_open"]) == "1" for r in gap)
    if not sessions:
        raise ValueError("no_halted_sessions")
    return {
        "scope": "seam_review_only",
        "code": code,
        "digests": [left.sha256, right.sha256],
        "overlap": overlap,
        "last_quote": str(previous["trade_date"]),
        "anchor": str(first),
        "halted_sessions": sessions,
        "previous_close": str(previous["close"]),
        "anchor_pre_close": str(current["pre_close"]),
        "anchor_close": str(current["close"]),
        "factor_events_for_review": checks["factor_gaps_after_halt"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left")
    parser.add_argument("right")
    args = parser.parse_args()
    with archive.SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='4s'"))
        with db.no_autoflush:
            print(json.dumps(audit_halt(db, args.left, args.right)))
