"""One frozen 600519.SH correction. Pipe the approved source.json then daily.json.

No network provider calls. Default dry-run; --apply SHA256 or --rollback SHA256
on a separate invocation. See docs/product/20261231-moutai-repair.md.
"""

import argparse
import hashlib
import json
import sys
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import bindparam, delete, insert, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import SessionLocal
from app.models.etf import AdjFactorHistory, ETFInfo, InstrumentDailyBar

CODE = "600519.SH"
START, END = date(2022, 10, 24), date(2025, 1, 2)
LEFT, RIGHT = date(2022, 10, 21), date(2025, 1, 3)
COUNT = 535
DIGEST = "180db831d6707aa82db695abba0d1e7a5e3e73768e91f897bdd74111260a9571"
TAG = "tushare:" + DIGEST[:12]
RAW = ("open", "high", "low", "close", "pre_close", "change_pct")
BAR = InstrumentDailyBar.__table__
HISTORY = AdjFactorHistory.__table__


class Conflict(ValueError):
    """Fail closed. Never include raw provider or database content."""


def require(ok, reason):
    if not ok:
        raise Conflict(reason)


def _day(raw):
    return datetime.strptime(raw, "%Y%m%d").date()


def _rate(close, previous):
    return (close / previous - 1) * 100


def validate(raw):
    """Bind both sanitized Tushare responses AND the complete original bar keys/values."""
    require(hashlib.sha256(raw).hexdigest() == DIGEST, "snapshot_digest")
    source, prices = [json.loads(line, parse_float=Decimal) for line in raw.splitlines()]
    for payload, name, start, end in (
        (source, "adj_factor", START, END),
        (prices, "daily", LEFT, RIGHT),
    ):
        require(
            payload["http"] == 200
            and payload["code"] == 0
            and payload["api_name"] == name
            and payload["params"]
            == {
                "ts_code": CODE,
                "start_date": start.strftime("%Y%m%d"),
                "end_date": end.strftime("%Y%m%d"),
            },
            "provider_identity",
        )
    factors = {_day(day): Decimal(value) for day, value in source["factors"]}
    daily = {_day(r["trade_date"]): r for r in prices["daily"]}
    snapshot = {date.fromisoformat(r["trade_date"]): r for r in source["bars"] + prices["guards"]}
    require(
        len(source["bars"]) == len(source["factors"]) == len(factors) == COUNT
        and len(prices["guards"]) == 2
        and len(prices["daily"]) == len(daily) == len(snapshot) == COUNT + 2,
        "incomplete_or_duplicate",
    )
    require(
        min(factors) == START
        and max(factors) == END
        and set(daily) == set(snapshot) == set(factors) | {LEFT, RIGHT},
        "session_mismatch",
    )
    for day, r in snapshot.items():
        upstream = daily[day]
        require(upstream["ts_code"] == CODE and r["is_synthetic"] is False, "symbol_or_synthetic")
        require(
            all(
                Decimal(r[k]) == Decimal(upstream["pct_chg" if k == "change_pct" else k])
                for k in RAW
            ),
            "price_conflict",
        )
        op, hi, lo, close, pre, pct = (Decimal(r[k]) for k in RAW)
        require(
            0 < lo <= min(op, close) <= max(op, close) <= hi
            and pre > 0
            and abs(_rate(close, pre) - pct) <= Decimal("0.000051"),
            "raw_price_inconsistent",
        )
        if day in factors:
            require(
                r["history_factor"] is None
                and r["history_source"] is None
                and factors[day] > 0
                and factors[day] != Decimal(r["adj_factor"]),
                "unexpected_initial_state",
            )
    return snapshot, factors


def metrics(snapshot, factors):
    """Returns in percentage points. Include transitions to both untouched guard days."""
    days = sorted(snapshot)
    changes = {}
    worst = Decimal(0)
    for prior, day in zip(days[:-1], days[1:], strict=True):
        a, b = snapshot[prior], snapshot[day]

        def price(row, factor):
            return Decimal(row["close"]) * Decimal(factor)

        old = _rate(price(b, b["adj_factor"]), price(a, a["adj_factor"]))
        new = _rate(
            price(b, factors.get(day, b["adj_factor"])),
            price(a, factors.get(prior, a["adj_factor"])),
        )
        error = abs(new - Decimal(b["change_pct"]))
        limit = Decimal("0.01") if day in (START, RIGHT) else Decimal("0.001")
        require(error <= limit, "adjusted_return_mismatch")
        worst = max(worst, error)
        if day in (START, date(2022, 10, 25), END, RIGHT):
            changes[str(day)] = {"before_pct": f"{old:.6f}", "after_pct": f"{new:.6f}"}
    return {"changes": changes, "max_error_pp": f"{worst:.6f}"}


def _read(db, stmt, lock):
    if lock:
        stmt = stmt.with_for_update(nowait=True)
    return db.execute(stmt).mappings().all()


def state(db, snapshot, factors, lock):
    stock = _read(
        db,
        select(ETFInfo.code).where(
            ETFInfo.code == CODE,
            ETFInfo.name == "贵州茅台",
            ETFInfo.market == "A股",
            ETFInfo.instrument_type == "STOCK",
            ETFInfo.status == "active",
        ),
        lock,
    )
    require(len(stock) == 1, "issuer_mismatch")
    bar = BAR.c
    rows = _read(
        db,
        select(
            bar.trade_date, *(bar[k] for k in RAW), bar.created_at, bar.is_synthetic, bar.adj_factor
        )
        .where(bar.etf_code == CODE, bar.trade_date.between(LEFT, RIGHT))
        .order_by(bar.trade_date),
        lock,
    )
    require(
        len(rows) == len(snapshot) and {r.trade_date for r in rows} == set(snapshot),
        "bar_coverage_drift",
    )
    h = HISTORY.c
    history = _read(
        db,
        select(HISTORY)
        .where(h.etf_code == CODE, h.trade_date.between(START, END))
        .order_by(h.trade_date),
        lock,
    )
    applied = bool(history)
    if applied:
        require(
            len(history) == len(factors) and {r.trade_date for r in history} == set(factors),
            "history_coverage_drift",
        )
        stamp = history[0].created_at
        require(
            stamp
            and all(
                r.source == TAG
                and r.adj_factor == factors[r.trade_date]
                and r.created_at == r.updated_at == stamp
                for r in history
            ),
            "foreign_or_modified_history",
        )
    for r in rows:
        b = snapshot[r.trade_date]
        require(
            not r.is_synthetic
            and r.created_at == datetime.fromisoformat(b["created_at"])
            and all(r[k] == Decimal(b[k]) for k in RAW),
            "bar_price_or_version_drift",
        )
        expected = Decimal(b["adj_factor"])
        if applied and r.trade_date in factors:
            expected = factors[r.trade_date]
        require(r.adj_factor == expected, "bar_factor_drift")
    return "repaired" if applied else "original"


def _write(db, snapshot, factors, rollback):
    changes = []
    for day, new in sorted(factors.items()):
        old = Decimal(snapshot[day]["adj_factor"])
        changes.append(
            {"d": day, "expected": new if rollback else old, "target": old if rollback else new}
        )
    # Fixed keys, compare-and-set under row locks. No generic upserts or overwrites.
    where = (
        (BAR.c.etf_code == CODE)
        & (BAR.c.trade_date == bindparam("d"))
        & (BAR.c.adj_factor == bindparam("expected"))
    )
    db.execute(update(BAR).where(where).values(adj_factor=bindparam("target")), changes)
    if rollback:
        db.execute(
            delete(HISTORY).where(
                HISTORY.c.etf_code == CODE,
                HISTORY.c.trade_date.in_(sorted(factors)),
                HISTORY.c.source == TAG,
            )
        )
    else:
        stamp = datetime.now(UTC).replace(tzinfo=None)
        db.execute(
            insert(HISTORY),
            [
                {
                    "etf_code": CODE,
                    "trade_date": day,
                    "adj_factor": factor,
                    "source": TAG,
                    "created_at": stamp,
                    "updated_at": stamp,
                }
                for day, factor in sorted(factors.items())
            ],
        )


def run(db, raw, *, apply=None, rollback=None):
    require(apply is None or rollback is None, "conflicting_action")
    token = rollback if rollback is not None else apply
    write = token is not None
    require(not write or token == DIGEST, "approval_digest")
    snapshot, factors = validate(raw)
    summary = metrics(snapshot, factors)
    target = "original" if rollback is not None else "repaired"
    with db.begin():
        if db.get_bind().dialect.name == "postgresql":
            if not write:
                db.execute(text("SET TRANSACTION READ ONLY"))
                db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            db.execute(text("SET LOCAL statement_timeout='6s'"))
            db.execute(text("SET LOCAL lock_timeout='750ms'"))
        before = state(db, snapshot, factors, write)
        changed = write and before != target
        if changed:
            _write(db, snapshot, factors, rollback is not None)
            require(state(db, snapshot, factors, False) == target, "postcheck_failed")
    return summary | {
        "symbol": CODE,
        "sha256": DIGEST,
        "dry_run": not write,
        "before": before,
        "after": target if changed else before,
        "matched_dates": COUNT,
        "daily_matches": COUNT + 2,
        "bar_changes": COUNT if changed else 0,
        "history_delta": (-COUNT if rollback else COUNT) if changed else 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true", help="read-only default")
    modes.add_argument("--apply", metavar="SHA256")
    modes.add_argument("--rollback", metavar="SHA256")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(400001)
        with SessionLocal() as db:
            result = run(db, raw, apply=args.apply, rollback=args.rollback)
    except (Conflict, SQLAlchemyError) as exc:
        reason = str(exc) if isinstance(exc, Conflict) else type(exc).__name__
        parser.exit(2, f"stopped: {reason}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
