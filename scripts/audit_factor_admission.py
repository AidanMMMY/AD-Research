"""One A-share seam candidate, frozen archive only. Never update or authorize repairs."""

import argparse
import hashlib
import json
import re
import zlib
from datetime import date
from decimal import Decimal
from itertools import pairwise

from sqlalchemy import select, text

from app.data.adjustment_quality import AdjustmentDiscontinuity, _check_persisted_range
from app.models.etf import ETFIndicator
from app.models.etl import Signal
from app.models.scoring import ETFScore
from app.services import ashare_archive as archive
from app.services.ashare_archive import Bar, Batch, Factor, Instrument
from scripts.moutai_factor_repair import END, LEFT, RAW, RIGHT, START

# Match the already audited Moutai cut, including the two *unchanged* outside quotes.
GUARDS = (LEFT, RIGHT)
EDGE = Decimal("0.01")
INNER = Decimal("0.001")


def _joins(rows, factors):
    """Calculate the actual candidate splice. Outside factors stay as stored."""
    rejects = []
    for a, b in pairwise(rows):
        f0 = factors.get(a.trade_date, a.adj_factor)
        f1 = factors.get(b.trade_date, b.adj_factor)
        change = (b.close * f1 / (a.close * f0) - 1) * 100
        error = abs(change - b.change_pct)
        if error > (EDGE if b.trade_date in (START, RIGHT) else INNER):
            rejects.append((str(b.trade_date), format(error, ".6f")))
    return rejects


def _source(instrument, job):
    if not job or not job.snapshot or not job.received:
        raise ValueError("no_frozen_source")
    if (
        job.code != instrument.code
        or job.state not in ("partial", "done")
        or not job.start
        or job.start > LEFT
        or job.end != archive.CUTOFF
    ):
        raise ValueError("source_window_or_state")
    data = zlib.decompress(job.snapshot)
    if hashlib.sha256(data).hexdigest() != job.sha256:
        raise ValueError("snapshot_digest")
    raw = json.loads(data)
    archive._identity(instrument, job, raw)
    quotes, diagnostics = archive.validate_prices(job.code, job.start, job.end, raw)
    if any(
        LEFT <= date.fromisoformat(day) <= RIGHT for day in diagnostics["factor_gaps_after_halt"]
    ):
        raise ValueError("resumption_review")
    return {q["trade_date"]: q for q in quotes if LEFT <= q["trade_date"] <= RIGHT}


def _covered(code, day):
    # The pre-existing price seam vanishes after repair. Only a separate guard survives.
    try:
        _check_persisted_range(code, day, day)
    except AdjustmentDiscontinuity:
        return True
    return False


def _exposure(db, code, downstream):
    following = db.scalars(
        select(Bar.trade_date)
        .where(Bar.etf_code == code, Bar.trade_date > END)
        .order_by(Bar.trade_date)
        .limit(299)
    ).all()
    until = following[-1] if following else END
    result = {"warmup_observed": len(following), "through": str(until)}
    models = (ETFIndicator, ETFScore, Signal) if downstream else (ETFIndicator,)
    for model in models:
        dates = db.scalars(
            select(model.trade_date).where(
                model.etf_code == code, model.trade_date.between(START, until)
            )
        ).all()
        result[model.__tablename__] = len(dates)
        if model is ETFIndicator:
            result["without_persistent_guard"] = sum(not _covered(code, d) for d in dates)
    return result


def audit(db, code, *, downstream=False):
    if not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", code):
        raise ValueError("invalid_code")
    stock = db.get(Instrument, code)
    if not stock or not archive._eligible(stock):
        raise ValueError("ineligible_stock")
    job = db.get(Batch, f"{code}:2020")
    rows = db.scalars(
        select(Bar)
        .where(Bar.etf_code == code, Bar.trade_date.between(LEFT, RIGHT))
        .order_by(Bar.trade_date)
    ).all()
    history = db.scalars(
        select(Factor).where(Factor.etf_code == code, Factor.trade_date.between(LEFT, RIGHT))
    ).all()
    by_day = {r.trade_date: r for r in rows}
    inner = [r for r in rows if START <= r.trade_date <= END]
    flags = []
    result = {
        "code": code,
        "write_allowed": False,
        "blockers": flags,
        "archive_state": job.state if job else None,
        "candidate_days": len(inner),
        "existing_inner_history": sum(START <= h.trade_date <= END for h in history),
        "exposure": _exposure(db, code, downstream),
    }
    if not downstream:
        flags.append("downstream_not_checked")
    elif result["exposure"]["etf_score"] or result["exposure"]["signal"]:
        flags.append("downstream_review_required")
    if result["exposure"]["without_persistent_guard"]:
        flags.append("indicator_quarantine_required")
    if result["exposure"]["warmup_observed"] < 299:
        flags.append("incomplete_warmup")
    if result["existing_inner_history"]:
        flags.append("existing_history_no_overwrite")
    if any(
        h.trade_date not in by_day or by_day[h.trade_date].adj_factor != h.adj_factor
        for h in history
    ):
        flags.append("history_conflict")
    if (
        len(rows) != len(by_day)
        or len(inner) + 2 != len(rows)
        or not {LEFT, START, END, RIGHT} <= by_day.keys()
        or any(
            r.is_synthetic is not False
            or not r.created_at
            or not r.adj_factor
            or r.adj_factor <= 0
            or not r.close
            or r.close <= 0
            or r.change_pct is None
            for r in rows
        )
    ):
        flags.append("invalid_bar_or_missing_guard")
        return result
    result["guard_basis"] = {str(d): str(by_day[d].adj_factor) for d in GUARDS}
    result["before_bad_joins"] = len(_joins(rows, {}))
    try:
        quotes = _source(stock, job)
    except (ValueError, zlib.error, KeyError, TypeError) as exc:
        flags.append(
            str(exc)
            if isinstance(exc, ValueError) and re.fullmatch("[a-z_]+", str(exc))
            else "invalid_snapshot"
        )
        return result
    result["sha256"] = job.sha256
    if quotes.keys() != by_day.keys():
        flags.append("quote_dates_drift")
        return result
    if any(any(getattr(r, k) != quotes[r.trade_date][k] for k in RAW) for r in rows):
        flags.append("price_conflict")
        return result
    if any(quotes[day]["adj_factor"] != by_day[day].adj_factor for day in GUARDS):
        flags.append("outside_factor_review")
    candidate = {r.trade_date: quotes[r.trade_date]["adj_factor"] for r in inner}
    result["changed_days"] = sum(r.adj_factor != candidate[r.trade_date] for r in inner)
    if not result["changed_days"]:
        flags.append("nothing_to_change")
    failed = _joins(rows, candidate)
    result.update(after_bad_joins=len(failed), first_errors_pp=failed[:5])
    if failed:
        flags.append("adjusted_return_mismatch")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("code")
    parser.add_argument(
        "--downstream",
        action="store_true",
        help="Also check score and signal, off by default for large tables",
    )
    args = parser.parse_args()
    with archive.SessionLocal() as db, db.begin(), db.no_autoflush:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='4s'"))
        print(json.dumps(audit(db, args.code, downstream=args.downstream)))
