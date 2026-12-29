"""Audit a completed weekly window. Read-only by default.

    python -m app.scripts.discovery_coverage --week 2026-12-21
    python -m app.scripts.discovery_coverage --week 2026-12-21 --apply-day 2026-11-25
    python -m app.scripts.discovery_coverage --week 2026-12-21 --market A股 --publish-missing

Only --apply-day requests one missing A-stock session. Do not run as a loop.
Inspect the receipt and re-audit before considering another day. --publish-missing
inserts only the latest completed week if absent and ready. No historical
revisions, indicator rebuild, user notification or model generation here.
"""

import argparse
import hashlib
import json
import math
from datetime import UTC, date, datetime

from sqlalchemy import insert, select, text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.discovery_edition import DiscoveryEdition
from app.models.etf import AdjFactorHistory as Factor
from app.models.etf import ETFInfo
from app.models.etf import InstrumentDailyBar as Bar
from app.models.etl import ETLLog
from app.services.discovery_editions import MARKETS, build, previous_week, publish_missing, sessions

STOCKS = (ETFInfo.market == "A股", ETFInfo.instrument_type == "STOCK", ETFInfo.status == "active")
FIELDS = "ts_code,trade_date,open,high,low,close,vol,amount,pre_close,pct_chg"


def audit(db: Session, market: str, week: date, *, now: datetime | None = None) -> dict:
    issue = db.get(DiscoveryEdition, (market, week))
    data = build(db, market, week)
    counts = data["valid_bars_by_date"]
    if issue:
        status = "already_published_untouched"
    elif week != previous_week(now or datetime.now(UTC)):
        status = "outside_current_window"
    elif data["reason"]:
        status = "not_ready"
    else:
        status = "ready_to_publish"
    return {
        "dry_run": True,
        "status": status,
        "market": market,
        "week": week.isoformat(),
        "frozen_eligible": issue.content["eligible"] if issue else None,
        "current_universe": data["universe"],
        "current_eligible": data["eligible"],
        "current_reason": data["reason"],
        "missing_valid_bars": [k for k, count in counts.items() if count == 0],
        "valid_bars_by_date": counts,
    }


def _fetch(day: date):
    from app.data.providers.tushare_provider import TushareProvider

    # fetch_daily_all_market also requests adjustment factors, silently defaulting
    # to 1 on failures. Only request prices here and join local dated evidence.
    try:
        provider = TushareProvider()
        provider._limiter.acquire()
        return provider._pro.daily(trade_date=day.strftime("%Y%m%d"), fields=FIELDS)
    except Exception as exc:
        raise RuntimeError(f"Tushare daily stopped ({type(exc).__name__})") from None


def _records(df, day: date, factors: dict) -> list[dict]:
    from app.data.transformers.normalizer import normalize
    from app.data.transformers.validator import validate_all

    if (
        df is None
        or df.empty
        or not set(FIELDS.split(",")).issubset(df.columns)
        or not df.trade_date.eq(day.strftime("%Y%m%d")).all()
        or df.trade_date.isna().any()
        or df.ts_code.duplicated().any()
    ):
        raise ValueError("empty, incomplete, wrong-date or duplicate source batch")
    frame = df.loc[df.ts_code.isin(factors), FIELDS.split(",")].rename(
        columns={"ts_code": "etf_code", "vol": "volume", "pct_chg": "change_pct"}
    )
    # Same units, rounding and validation as the A-stock pipeline.
    frame = normalize(frame)
    if not validate_all(frame, list(factors), market="A股", block_missing_ratio=0.05).is_valid:
        raise ValueError("source validation or coverage failed")
    rows = frame.to_dict(orient="records")
    for row in rows:
        for key in ("open", "high", "low", "close", "volume", "amount", "pre_close"):
            if row[key] is None or not math.isfinite(row[key]) or row[key] <= 0:
                raise ValueError("invalid prices, amount or volume")
        pct = row["change_pct"]
        if pct is None or not math.isfinite(pct) or abs(pct) >= 10000:
            raise ValueError("invalid change")
        row["adj_factor"] = factors[row["etf_code"]]
        row["is_synthetic"] = False
    return rows


def repair_day(db: Session, week: date, day: date, *, now: datetime) -> dict:
    """Caller owns transaction. Fail closed if the day is even partially populated."""
    if week != previous_week(now) or day not in sessions("A股", week):
        raise ValueError("only a trading day in the latest completed edition window is allowed")
    if db.get_bind().dialect.name == "postgresql" and not db.scalar(
        text("SELECT pg_try_advisory_xact_lock(798360129)")
    ):
        raise RuntimeError("another repair is running")
    if db.scalar(
        select(Bar.etf_code)
        .join(ETFInfo, Bar.etf_code == ETFInfo.code)
        .where(*STOCKS, Bar.trade_date == day)
        .limit(1)
    ):
        raise ValueError("existing bars, no request made")
    codes = set(db.scalars(select(ETFInfo.code).where(*STOCKS)))
    factors = {
        code: value
        for code, value in db.execute(
            select(Factor.etf_code, Factor.adj_factor).where(
                Factor.trade_date == day, Factor.source == "tushare", Factor.adj_factor > 0
            )
        )
        if code in codes and value.is_finite()
    }
    if not codes or len(factors) < 0.95 * len(codes):
        raise ValueError("insufficient dated adjustment factors, no request made")
    rows = _records(_fetch(day), day, factors)
    if len(rows) < 0.95 * len(codes):
        raise ValueError("insufficient matched stocks")
    # Any racing duplicate aborts the transaction, including prior chunks.
    for start in range(0, len(rows), 500):
        db.execute(insert(Bar), rows[start : start + 500])
    receipt = {
        "date": day.isoformat(),
        "week": week.isoformat(),
        "universe": len(codes),
        "dated_factors": len(factors),
        "inserted": len(rows),
        "factor_source": "adj_factor_history.tushare",
        "codes_sha256": hashlib.sha256(
            "\n".join(sorted(row["etf_code"] for row in rows)).encode()
        ).hexdigest(),
    }
    db.add(
        ETLLog(
            job_name="discovery_missing_day_repair",
            source="tushare",
            status="success",
            start_time=now,
            end_time=datetime.now(UTC),
            records_count=len(rows),
            extra_data=receipt,
        )
    )
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", choices=MARKETS, default="A股")
    parser.add_argument("--week", type=date.fromisoformat, help="Monday of a completed week")
    writes = parser.add_mutually_exclusive_group()
    writes.add_argument(
        "--apply-day", type=date.fromisoformat, help="Fetch and insert one missing A-stock day"
    )
    writes.add_argument(
        "--publish-missing", action="store_true", help="Insert one ready, missing current edition"
    )
    args = parser.parse_args()
    now = datetime.now(UTC)
    week = args.week or previous_week(now)
    if week.weekday() or week > previous_week(now):
        parser.error("choose a Monday of a completed week")
    if args.apply_day and args.market != "A股":
        parser.error("repair only supports A shares")
    if (args.apply_day or args.publish_missing) and args.week != previous_week(now):
        parser.error("writes require explicit --week for the latest completed week")
    with SessionLocal.begin() as db:
        if db.get_bind().dialect.name == "postgresql":
            if not (args.apply_day or args.publish_missing):
                db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SET LOCAL statement_timeout = '10s'"))
            db.execute(text("SET LOCAL lock_timeout = '2s'"))
        if args.apply_day:
            result = repair_day(db, week, args.apply_day, now=now)
        elif args.publish_missing:
            inserted = publish_missing(db, args.market, week, now=now)
            result = {
                "market": args.market,
                "week": week.isoformat(),
                "status": "published" if inserted else "already_published_untouched",
            }
        else:
            result = audit(db, args.market, week, now=now)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(f"Stopped without committing: {exc}") from None
