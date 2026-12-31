"""Read-only, fixed-scope admission checks for the 2026 interior gaps.

Run with python -m scripts.audit_archive_interior. Never fetch, publish or enqueue.
Quote admission is independent from permission to fill individual valuation fields.
"""

import hashlib
import json
import zlib
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise

from sqlalchemy import func, select, text

from app.services import ashare_archive as archive
from app.services.ashare_archive import Bar, Batch, Factor, Fundamental, Instrument
from app.services.ashare_archive_fund import FUND_FIELDS, fund_patch, validate_fund
from app.services.ashare_archive_validate import validate_prices

BATCHES = tuple(f"00000{i}.SZ:2020" for i in (1, 2, 6, 7))
TARGETS = tuple(date(2026, month, day) for month, day in ((7, 2), (7, 6), (7, 7), (7, 8), (8, 18)))


def _load(db, key):
    if key not in BATCHES:
        raise ValueError("out_of_scope")
    job = db.get(Batch, key)
    if not job or job.state != "partial" or not job.snapshot or not job.received:
        raise ValueError("no_partial_snapshot")
    if job.code != key.split(":")[0] or job.start != date(2020, 1, 1) or job.end != archive.CUTOFF:
        raise ValueError("identity_window")
    data = zlib.decompress(job.snapshot)
    if hashlib.sha256(data).hexdigest() != job.sha256:
        raise ValueError("snapshot_digest")
    raw = json.loads(data)
    archive._identity(db.get(Instrument, job.code), job, raw)
    prices, diag = validate_prices(job.code, job.start, job.end, raw)
    funds, _ = validate_fund(job.code, job.start, job.end, raw)
    return job, raw, {p["trade_date"]: p for p in prices}, {f["trade_date"]: f for f in funds}, diag


def _groups(days, missing):
    """Each maximal consecutive missing run needs two independently present open-day anchors."""
    i = 0
    while i < len(days):
        if days[i] not in missing:
            i += 1
            continue
        start = i
        while i < len(days) and days[i] in missing:
            i += 1
        yield days[max(0, start - 1) : min(len(days), i + 1)], days[start:i]


def _bad_notional(row):
    # Frozen raw lots retain hundredths, unlike the DB's whole-lot volume.
    shares = Decimal(str(row["vol"])) * 100
    yuan = Decimal(str(row["amount"])) * 1000
    low = shares * Decimal(str(row["low"]))
    high = shares * Decimal(str(row["high"]))
    return not low - Decimal("0.01") <= yuan <= high + Decimal("0.01")


def _screen(days, gaps, prices, bars, history, stops, bad_notional):
    flags = set()
    if days[0] not in bars or days[-1] not in bars:
        flags.add("missing_anchor")
    if bad_notional.intersection(days):
        flags.add("amount_outside_price_range")
    if stops.intersection(days):
        flags.add("suspension_or_resumption")
    if not all(d in prices for d in days):
        return sorted(flags | {"no_frozen_quote"})
    if len({prices[d]["adj_factor"] for d in days}) != 1:
        flags.add("corporate_action_review")
    for left, right in pairwise(days):
        if prices[left]["close"] != prices[right]["pre_close"]:
            flags.add("previous_close")
    for day in days:
        q = prices[day]
        stored = history.get(day)
        if not stored or stored.source != "tushare":
            flags.add("missing_trusted_history")
        elif stored.adj_factor != q["adj_factor"]:
            rounded = q["adj_factor"].quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            flags.add(
                "three_decimal_history" if rounded == stored.adj_factor else "factor_conflict"
            )
        if day not in gaps:
            bar = bars.get(day)
            if not bar or any(getattr(bar, k) != v for k, v in q.items() if k != "adj_factor"):
                flags.add("anchor_fields")
            if not bar or not stored or bar.adj_factor != stored.adj_factor:
                flags.add("anchor_factor")
    return sorted(flags)


def _valuation(day, incoming, current, latest):
    if not incoming:
        return {"hold": "source_missing"}
    if not latest or day > latest:
        return {"hold": "no_current_anchor"}
    if not current:
        return {"hold": "no_existing_row"}
    patch, conflicts = fund_patch(current, incoming)
    return {
        "existing": True,
        "missing_source": [k for k in FUND_FIELDS if incoming[k] is None],
        "conflicts": conflicts,
        "nulls_with_source": [k for k in FUND_FIELDS if patch.get(k) is not None],
    }


def audit(db, key):
    job, raw, prices, funds, diag = _load(db, key)
    days = sorted(date.fromisoformat(d["cal_date"]) for d in raw["trade_cal"] if int(d["is_open"]))
    stops = {date.fromisoformat(d["trade_date"]) for d in raw["suspend_d"]}
    # Read only targets and their immediate calendar neighbors, not all historical bars.
    window = {
        days[i + j]
        for i, d in enumerate(days)
        if d in TARGETS
        for j in (-1, 0, 1)
        if 0 <= i + j < len(days)
    }
    bad_notional = {
        d
        for row in raw["daily"]
        if (d := date.fromisoformat(row["trade_date"])) in window and _bad_notional(row)
    }
    code = job.code

    def by_day(model):
        return {
            row.trade_date: row
            for row in db.scalars(
                select(model).where(model.etf_code == code, model.trade_date.in_(window))
            )
        }

    bars, history = by_day(Bar), by_day(Factor)
    current = {
        r["trade_date"]: r
        for r in db.execute(
            select(Fundamental.__table__).where(
                Fundamental.stock_code == code, Fundamental.trade_date.in_(TARGETS)
            )
        ).mappings()
    }
    latest = db.scalar(
        select(func.max(Fundamental.trade_date)).where(Fundamental.stock_code == code)
    )
    runs = []
    missing = set(TARGETS) - bars.keys()
    for interval, gaps in _groups(days, missing):
        reasons = _screen(interval, gaps, prices, bars, history, stops, bad_notional)
        runs.append(
            {
                "anchors": [str(d) for d in interval if d not in gaps and d in bars],
                "days": list(map(str, gaps)),
                "hold": reasons,
                "source_factors": sorted(
                    {str(prices[d]["adj_factor"]) for d in interval if d in prices}
                ),
                "stored_factors": sorted(
                    {str(history[d].adj_factor) for d in interval if d in history}
                ),
                "valuation": {
                    str(d): _valuation(d, funds.get(d), current.get(d), latest) for d in gaps
                },
            }
        )
    return {
        "batch": key,
        "sha256": job.sha256,
        "open_days": diag["open_days"],
        "reported_halts": diag["suspended_days"],
        "closed": sorted(map(str, set(TARGETS) - set(days))),
        "already_present": sorted(map(str, set(TARGETS) & bars.keys())),
        "eligible_quotes": sum(len(run["days"]) for run in runs if not run["hold"]),
        "eligible_null_fills": sum(
            len(day["nulls_with_source"])
            for run in runs
            if not run["hold"]
            for day in run["valuation"].values()
            if not day.get("hold") and not day["conflicts"]
        ),
        "runs": runs,
    }


def main():
    with archive.SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='4s'"))
        with db.no_autoflush:
            for key in BATCHES:
                try:
                    result = audit(db, key)
                except (ValueError, KeyError, TypeError, zlib.error) as exc:
                    # Keep fixed validation codes. Never echo source data or provider messages.
                    reason = str(exc)
                    if not reason.isascii() or not reason.isidentifier() or len(reason) > 50:
                        reason = type(exc).__name__
                    result = {"batch": key, "blocked": reason}
                print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
