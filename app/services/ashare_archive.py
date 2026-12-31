"""Bounded, opt-in A-share archive. Snapshots and receipts are private, never API responses."""

import hashlib
import json
import re
import zlib
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import SessionLocal
from app.data.adjustment_quality import suspect
from app.models.etf import AdjFactorHistory as Factor
from app.models.etf import AShareArchiveBatch as Batch
from app.models.etf import ETFInfo as Instrument
from app.models.etf import InstrumentDailyBar as Bar
from app.models.etf import StockFundamental as Fundamental
from app.services.ashare_archive_fund import fund_patch, validate_fund
from app.services.ashare_archive_source import ArchiveSourceError, fetch
from app.services.ashare_archive_validate import validate_prices

CUTOFF = date(2026, 12, 30)
PILOT = "600000.SH:2000"
CONTROL = "_control"
SHANGHAI = timedelta(hours=8)
# This resumption explicitly lacked an ex-rights reference. See the dated issuer filing.
RESUMPTIONS = {("600000.SH", "2006-05-12"): Decimal("1.3")}
EXCHANGES = {"SH": "SSE", "SZ": "SZSE", "BJ": "BSE"}


def _size(db):
    if db.get_bind().dialect.name == "postgresql":
        return db.scalar(text("SELECT pg_database_size(current_database())"))
    return 0


def _eligible(i):
    return (
        i
        and i.instrument_type == "STOCK"
        and i.market == "A股"
        and i.status == "active"
        and not i.delist_date
    )


def seed(db, *, pilot_only=True):
    """Freeze membership and dates once. No import on migration, boot or UI reads."""
    now = datetime.now(UTC)
    control = db.get(Batch, CONTROL)
    if not control:
        if not pilot_only:
            raise ValueError("pilot_required")
        control = Batch(
            batch=CONTROL,
            code="-",
            priority=-1,
            state="pilot",
            available=now,
            receipt={"database_bytes": _size(db), "cutoff": str(CUTOFF)},
        )
        db.add(control)
    if not pilot_only:
        pilot = db.get(Batch, PILOT)
        if (
            not pilot
            or pilot.state != "done"
            or not pilot.receipt.get("bars")
            or not pilot.receipt.get("funds")
        ):
            raise ValueError("pilot_not_verified")
        if control.state not in ("pilot", "active"):
            raise ValueError("paused")
        control.state = "active"
    existing = set(db.scalars(select(Batch.batch)))
    rows = []
    scope = select(Instrument).where(
        Instrument.market == "A股",
        Instrument.instrument_type == "STOCK",
        Instrument.status == "active",
    )
    if pilot_only:
        scope = scope.where(Instrument.code == "600000.SH")
    for i in db.scalars(scope):
        if (
            not _eligible(i)
            or not i.list_date
            or i.list_date > CUTOFF
            or not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", i.code)
        ):
            key = i.code + ":identity"
            if key not in existing:
                rows.append(
                    {
                        "batch": key,
                        "code": i.code,
                        "priority": 99,
                        "state": "identity",
                        "available": now,
                        "attempts": 0,
                    }
                )
            continue
        for year in (2020, 2010, 2000):
            start = max(i.list_date, date(year, 1, 1))
            end = min(date(year + 9, 12, 31), CUTOFF)
            key = f"{i.code}:{year}"
            if start > end or key in existing or (pilot_only and key != PILOT):
                continue
            # Interleave early-history candidates and more recent coverage.
            priority = 0 if key == PILOT else (1 if year == 2000 else 2 if year == 2020 else 3)
            rows.append(
                {
                    "batch": key,
                    "code": i.code,
                    "listed": i.list_date,
                    "start": start,
                    "end": end,
                    "priority": priority,
                    "state": "queued",
                    "attempts": 0,
                    "available": now,
                }
            )
    for group in ("identity", "queued"):
        _insert(db, Batch, [r for r in rows if r["state"] == group])
    return dict(Counter(r["state"] for r in rows))


def _insert(db, model, rows):
    for offset in range(0, len(rows), 250):
        db.execute(insert(model.__table__), rows[offset : offset + 250])


def freeze(job, snapshots, now):
    data = json.dumps(
        snapshots, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    job.snapshot = zlib.compress(data, 6)
    job.sha256 = hashlib.sha256(data).hexdigest()
    job.received = now


def _identity(i, j, raw):
    basic = raw["stock_basic"]
    if (
        not _eligible(i)
        or not i.list_date
        or i.list_date != j.listed
        or j.start < i.list_date
        or len(basic) != 1
    ):
        raise ValueError("identity")
    s = basic[0]
    if (
        s.get("ts_code") != i.code
        or s.get("name") != i.name
        or s.get("list_date") != i.list_date.strftime("%Y%m%d")
        or s.get("list_status") != "L"
        or s.get("delist_date")
        or s.get("exchange") != EXCHANGES[i.code[-2:]]
    ):
        raise ValueError("source_identity")


def _match(old, new):
    return not old.is_synthetic and all(
        getattr(old, k) == new[k] for k in ("open", "high", "low", "close", "pre_close")
    )


def _anchor(old, new):
    # Allow only the rounding of a vintage printed to three decimals.
    return (
        _match(old, new)
        and old.adj_factor
        and abs(old.adj_factor - new["adj_factor"]) <= Decimal("0.0005")
        and abs(old.adj_factor / new["adj_factor"] - 1) <= Decimal("0.0002")
    )


def _first(db, code):
    return db.scalar(
        select(Bar.trade_date).where(Bar.etf_code == code).order_by(Bar.trade_date).limit(1)
    )


def _end(j):
    return min(CUTOFF, j.end + timedelta(days=8))


def _prepend(db, j, prices, old, factors, diagnostics):
    """Insert only a continuous leading prefix. Never splice internal holes."""
    first = _first(db, j.code)
    if not first or first > _end(j) or first <= j.start:
        return [], "no_contiguous_prefix"
    by_day = {b["trade_date"]: b for b in prices}
    if first not in by_day or first not in old or not _anchor(old[first], by_day[first]):
        return [], "right_anchor_mismatch"
    if first in factors and factors[first].adj_factor != old[first].adj_factor:
        return [], "anchor_conflict"
    prefix = [b for b in prices if b["trade_date"] < first]
    if not prefix or prefix[-1]["trade_date"] > j.end:
        return [], "no_contiguous_prefix"
    for pos, b in enumerate(prefix + [by_day[first]]):
        day = b["trade_date"]
        if day < first and day in factors and factors[day].adj_factor != b["adj_factor"]:
            return [], "stored_factor_conflict"
        if not pos:
            continue
        prior = prefix[pos - 1]
        f = old[first].adj_factor if day == first else b["adj_factor"]
        if suspect(
            j.code,
            prior["trade_date"],
            day,
            prior["close"],
            b["close"],
            prior["adj_factor"],
            f,
            b["pre_close"],
        ):
            return [], "suspicious_seam"
        if str(day) in diagnostics["factor_gaps_after_halt"]:
            expected = RESUMPTIONS.get((j.code, str(day)))
            if not expected or abs(f / prior["adj_factor"] - expected) > Decimal("0.001"):
                return [], "resumption_needs_evidence"
    return prefix, "verified_prefix"


def publish(db, j):
    """Caller owns the transaction. Any conflict or verification failure rolls it all back."""
    data = zlib.decompress(j.snapshot)
    if hashlib.sha256(data).hexdigest() != j.sha256:
        raise ValueError("snapshot_digest")
    raw = json.loads(data)
    issuer = db.get(Instrument, j.code, with_for_update=True)
    _identity(issuer, j, raw)
    prices, diag = validate_prices(j.code, j.start, _end(j), raw)
    valuations, details = validate_fund(j.code, j.start, _end(j), raw)
    old = {
        r.trade_date: r
        for r in db.scalars(
            select(Bar).where(Bar.etf_code == j.code, Bar.trade_date.between(j.start, _end(j)))
        )
    }
    factors = {
        r.trade_date: r
        for r in db.scalars(
            select(Factor).where(
                Factor.etf_code == j.code, Factor.trade_date.between(j.start, _end(j))
            )
        )
    }
    prefix, reason = _prepend(db, j, prices, old, factors, diag)
    tag = "ts:" + j.sha256[:16]
    hist = [
        {
            "etf_code": j.code,
            "trade_date": b["trade_date"],
            "adj_factor": b["adj_factor"],
            "source": tag,
        }
        for b in prefix
        if b["trade_date"] not in factors
    ]
    comparable = {
        b["trade_date"]
        for b in prices
        if b["trade_date"] in old and _match(old[b["trade_date"]], b)
    }
    permitted = comparable | {b["trade_date"] for b in prefix}
    current = db.scalar(
        select(func.max(Fundamental.trade_date)).where(Fundamental.stock_code == j.code)
    )
    existing = {
        r["trade_date"]: r
        for r in db.execute(
            select(Fundamental.__table__).where(
                Fundamental.stock_code == j.code, Fundamental.trade_date.between(j.start, j.end)
            )
        ).mappings()
    }
    funds = []
    conflicts = Counter()
    filled = []
    skipped = 0
    for r in valuations:
        day = r["trade_date"]
        if day > j.end:
            continue
        # Do not introduce a stale archival value as the current market cap.
        if day not in permitted or not current or day > current:
            skipped += 1
            continue
        if day not in existing:
            funds.append(r)
            continue
        updates, issues = fund_patch(existing[day], r)
        conflicts.update(issues)
        if updates and not issues:
            filled.append((day, updates))
    # Guard against future changes to the archive writer or a second writer racing it.
    if prefix and _first(db, j.code) != min(old):
        raise ValueError("anchor_moved")
    _insert(db, Bar, prefix)
    _insert(db, Factor, hist)
    _insert(db, Fundamental, funds)
    for day, patch in filled:
        stmt = (
            update(Fundamental.__table__)
            .where(
                Fundamental.stock_code == j.code,
                Fundamental.trade_date == day,
                *(getattr(Fundamental, k).is_(None) for k in patch),
            )
            .values(**patch)
        )
        if db.execute(stmt).rowcount != 1:
            raise ValueError("concurrent_update")
    if prefix:
        n = db.scalar(
            select(func.count())
            .select_from(Bar)
            .join(
                Factor,
                (Bar.etf_code == Factor.etf_code)
                & (Bar.trade_date == Factor.trade_date)
                & (Bar.adj_factor == Factor.adj_factor),
            )
            .where(
                Bar.etf_code == j.code, Bar.trade_date.between(j.start, prefix[-1]["trade_date"])
            )
        )
        if n != len(prefix):
            raise ValueError("paired_readback")
    if funds:
        n = db.scalar(
            select(func.count())
            .select_from(Fundamental)
            .where(
                Fundamental.stock_code == j.code,
                Fundamental.trade_date.in_([r["trade_date"] for r in funds]),
            )
        )
        if n != len(funds):
            raise ValueError("fund_readback")
    misses = [
        str(b["trade_date"])
        for b in prices
        if b["trade_date"] <= j.end and b["trade_date"] not in permitted
    ]
    return {
        "bars": len(prefix),
        "history": len(hist),
        "funds": len(funds),
        "patches": len(filled),
        "source": "tushare",
        "reason": reason,
        "unmatched": misses,
        "skipped_fund": skipped,
        "factor_differences": sum(
            1
            for b in prices
            if b["trade_date"] in comparable and old[b["trade_date"]].adj_factor != b["adj_factor"]
        ),
        "conflicts": dict(conflicts),
        "prices": diag,
        "valuation": details,
        "last_bar": str(prefix[-1]["trade_date"]) if prefix else None,
        "history_days": [str(r["trade_date"]) for r in hist],
        "fund_days": [str(r["trade_date"]) for r in funds],
        "patch_days": {str(d): sorted(p) for d, p in filled},
    }


def _claim(db, now, *, resume_amount=None):
    control = db.get(Batch, CONTROL, with_for_update=True)
    if not control or control.state not in ("pilot", "active"):
        return {"status": "inactive"}
    zone = now + SHANGHAI
    day = zone.replace(hour=0, minute=0, second=0, microsecond=0) - SHANGHAI
    if _size(db) - control.receipt["database_bytes"] >= 7 * 1024**3:
        control.state = "capacity"
        return {"status": "capacity"}
    # Due checks in SQL preserve UTC semantics on both PostgreSQL and SQLite.
    if not db.scalar(select(Batch.batch).where(Batch.batch == CONTROL, Batch.available <= now)):
        return {"status": "cooldown"}
    running = db.scalar(select(Batch).where(Batch.state == "running").with_for_update())
    if running:
        if (
            (
                running.started if running.started.tzinfo else running.started.replace(tzinfo=UTC)
            ).astimezone(UTC)
        ) > now - timedelta(minutes=15):
            return {"status": "busy"}
        running.state = "queued" if running.attempts < 3 else "held"
        running.receipt = {"reason": "lease_expired"}
        db.flush()
    usage = control.receipt
    stamp = day.isoformat()
    attempts = usage.get("runs", 0) if usage.get("day") == stamp else 0
    recent = list(
        db.scalars(
            select(Batch.state)
            .where(Batch.started.is_not(None))
            .order_by(Batch.started.desc())
            .limit(5)
        )
    )
    if recent == ["held"] * 5:
        control.state = "review"
        return {"status": "review"}
    completed = db.scalar(select(func.count()).select_from(Batch).where(Batch.state == "done"))
    if attempts >= (12 if completed < 8 else 144):
        return {"status": "daily_limit"}
    if resume_amount is not None:
        # Explicit local re-validation only. No queued work, HTTP retries, or
        # permission holds can be picked up by this operation.
        j = db.get(Batch, resume_amount, with_for_update=True)
        if (
            control.state != "active"
            or not j
            or j.state != "held"
            or j.attempts != 1
            or not j.snapshot
            or not j.sha256
            or j.receipt != {"reason": "invalid_number", "detail": {"field": "amount"}}
        ):
            return {"status": "not_eligible"}
    else:
        # Round-robin across the three date bands; include the explicit canary first.
        priorities = (1, 2, 3)
        turn = priorities[attempts % 3]
        stmt = select(Batch).where(Batch.state == "queued", Batch.available <= now)
        if control.state == "pilot":
            stmt = stmt.where(Batch.batch == PILOT)
        j = db.scalar(
            stmt.order_by(
                (Batch.priority == 0).desc(),
                (Batch.priority == turn).desc(),
                Batch.priority,
                Batch.batch,
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )
    if not j:
        return {"status": "empty"}
    control.receipt = {**usage, "day": stamp, "runs": attempts + 1}
    j.attempts += 1
    j.started = now
    j.state = "running"
    return j.batch, j.attempts, j.code, j.start, _end(j), j.snapshot is not None


def _owned(db, key, attempt):
    j = db.get(Batch, key, with_for_update=True)
    if not j or j.state != "running" or j.attempts != attempt:
        raise ValueError("lease_changed")
    return j


def run_next(*, resume_amount=None):
    with SessionLocal.begin() as db:
        claim = _claim(db, datetime.now(UTC), resume_amount=resume_amount)
    if isinstance(claim, dict):
        return claim
    key, attempt, code, start, end, has_snapshot = claim
    try:
        if not has_snapshot:
            raw = fetch(code, start, end)
            with SessionLocal.begin() as db:
                freeze(_owned(db, key, attempt), raw, datetime.now(UTC))
        with SessionLocal.begin() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET LOCAL lock_timeout='750ms'"))
                db.execute(text("SET LOCAL statement_timeout='8s'"))
            j = _owned(db, key, attempt)
            summary = publish(db, j)
            j.state = (
                "partial"
                if (
                    summary["unmatched"]
                    or summary["skipped_fund"]
                    or summary["conflicts"]
                    or summary["valuation"]["gaps"]
                )
                else "done"
            )
            if resume_amount is not None:
                summary["resumed_from"] = j.receipt
            j.receipt = summary
            j.finished = datetime.now(UTC)
            result = {
                "status": j.state,
                "batch": key,
                **{k: summary[k] for k in ("bars", "history", "funds", "patches", "reason")},
            }
        return result
    except (ValueError, SQLAlchemyError, zlib.error) as exc:
        source = isinstance(exc, ArchiveSourceError)
        reason = exc.reason if source else type(exc).__name__
        if isinstance(exc, ValueError) and not source:
            reason = str(exc)[:96] if re.fullmatch(r"[a-zA-Z0-9 ._:-]+", str(exc)) else "validation"
        retry = (
            source and reason.startswith(("rate:", "transport:", "timeout:", "http:"))
        ) or isinstance(exc, SQLAlchemyError)
        delay = max(900 * attempt, getattr(exc, "cooldown", 0))
        with SessionLocal.begin() as db:
            control = db.get(Batch, CONTROL, with_for_update=True)
            j = _owned(db, key, attempt)
            j.state = "queued" if retry and attempt < 3 else "held"
            j.receipt = {"reason": reason, "detail": getattr(exc, "diagnostics", {})}
            j.available = datetime.now(UTC) + timedelta(seconds=delay)
            if source:
                control.available = j.available
                if reason.startswith("permission:"):
                    control.state = "permission"
            if j.batch == PILOT and j.state == "held":
                control.state = "held"
            result = {"status": j.state, "batch": key, "reason": reason}
        return result
