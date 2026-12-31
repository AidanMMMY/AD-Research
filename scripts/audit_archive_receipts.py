"""Check at most 12 Shanghai-day archive slice receipts against frozen sources and current rows.

Counts describe slices last claimed on the requested day, not every attempt. No upstream I/O.
"""

import argparse
import hashlib
import json
import zlib
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from app.services import ashare_archive as archive
from app.services.ashare_archive import Bar, Batch, Factor, Fundamental, Instrument
from app.services.ashare_archive_fund import FUND_FIELDS

ZONE = ZoneInfo("Asia/Shanghai")


def _days(values, count, expected):
    days = {date.fromisoformat(value) for value in values}
    if len(days) != len(values) or len(days) != count or not days <= expected:
        raise ValueError("invalid_receipt_dates")
    return days


def _check(db, job):
    receipt = job.receipt
    data = zlib.decompress(job.snapshot)
    if hashlib.sha256(data).hexdigest() != job.sha256:
        raise ValueError("snapshot_digest")
    raw = json.loads(data)
    archive._identity(db.get(Instrument, job.code), job, raw)
    end = archive._end(job)
    prices, diagnostics = archive.validate_prices(job.code, job.start, end, raw)
    funds, _ = archive.validate_fund(job.code, job.start, end, raw)
    values = {r["trade_date"]: r for r in funds if r["trade_date"] <= job.end}
    quotes = {r["trade_date"]: r for r in prices if r["trade_date"] <= job.end}
    inserted = _days(receipt["fund_days"], receipt["funds"], values.keys())
    patched = _days(receipt["patch_days"], receipt["patches"], values.keys())
    if inserted & patched:
        raise ValueError("overlapping_dates")
    expected = {d: FUND_FIELDS for d in inserted}
    for d in patched:
        fields = receipt["patch_days"][str(d)]
        if (
            not fields
            or len(set(fields)) != len(fields)
            or any(k not in FUND_FIELDS or values[d][k] is None for k in fields)
        ):
            raise ValueError("invalid_patch_fields")
        expected[d] = fields
    stored = {
        r["trade_date"]: r
        for r in db.execute(
            select(Fundamental.__table__).where(
                Fundamental.stock_code == job.code, Fundamental.trade_date.in_(expected.keys())
            )
        ).mappings()
    }
    anchor = date.fromisoformat(receipt["last_bar"]) if receipt["last_bar"] else None
    prefix = {d for d in quotes if anchor and d <= anchor}
    if len(prefix) != receipt["bars"] or (anchor and anchor not in prefix):
        raise ValueError("invalid_prefix")
    history = _days(receipt["history_days"], receipt["history"], prefix)
    misses = _days(receipt["unmatched"], len(receipt["unmatched"]), quotes.keys())
    if misses & (prefix | expected.keys()):
        raise ValueError("invalid_misses")
    bars = {
        b.trade_date: b
        for b in db.scalars(
            select(Bar).where(
                Bar.etf_code == job.code, Bar.trade_date.in_(prefix | misses | expected.keys())
            )
        )
    }
    factors = {
        f.trade_date: f
        for f in db.scalars(
            select(Factor).where(Factor.etf_code == job.code, Factor.trade_date.in_(prefix))
        )
    }
    drift = {
        "bar_rows": sum(
            d not in bars or any(getattr(bars[d], k) != v for k, v in quotes[d].items())
            for d in prefix
        ),
        "factor_rows": sum(
            d not in factors
            or factors[d].adj_factor != quotes[d]["adj_factor"]
            or (d in history and factors[d].source != "ts:" + job.sha256[:16])
            for d in prefix
        ),
        "fund_rows": sum(
            d not in stored or any(stored[d][k] != values[d][k] for k in fields)
            for d, fields in expected.items()
        ),
        "fund_price_rows": sum(
            d not in bars or not archive._match(bars[d], quotes[d]) for d in expected
        ),
    }
    first = archive._first(db, job.code)
    return {
        "sha": job.sha256[:12],
        "checked_bars": len(prefix),
        "history_inserted": len(history),
        "checked_funds": len(inserted),
        "checked_patches": len(patched),
        "patch_fields": sum(len(expected[d]) for d in patched),
        "mismatches": drift,
        "unmatched": len(misses),
        "still_missing": len(misses - bars.keys()),
        "existing_price_mismatch": sum(
            not archive._match(bars[d], quotes[d]) for d in misses & bars.keys()
        ),
        "missing_day_sample": sorted(map(str, misses - bars.keys()))[:5],
        "factor_gaps_after_halt": diagnostics["factor_gaps_after_halt"][:5],
        "stored_start": str(first) if first else None,
        "beyond_anchor_window": bool(first and first > end),
        "frozen_end": str(end),
        "last_frozen_quote": str(prices[-1]["trade_date"]) if prices else None,
    }


def audit(db, day, limit=12):
    if not 1 <= limit <= 12:
        raise ValueError("limit")
    start = datetime.combine(day, time.min, ZONE).astimezone(UTC)
    keys = list(
        db.scalars(
            select(Batch.batch)
            .where(
                Batch.started >= start,
                Batch.started < start + timedelta(days=1),
                Batch.batch != archive.CONTROL,
            )
            .order_by(Batch.started.desc(), Batch.batch)
            .limit(limit + 1)
        )
    )
    results = []
    for key in keys[:limit][::-1]:
        job = db.get(Batch, key)
        instant = job.started if job.started.tzinfo else job.started.replace(tzinfo=UTC)
        result = {"batch": key, "state": job.state, "started": instant.astimezone(ZONE).isoformat()}
        if job.state in ("partial", "done") and job.finished:
            try:
                result.update(_check(db, job))
            except (ValueError, KeyError, TypeError, AttributeError, zlib.error) as exc:
                result["unverified"] = type(exc).__name__
        else:
            result["unverified"] = "no_committed_receipt"
        results.append(result)
    return {"day": str(day), "older_slices_omitted": len(keys) > limit, "records": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    args = parser.parse_args()
    with archive.SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='4s'"))
        with db.no_autoflush:
            print(json.dumps(audit(db, args.day)))
