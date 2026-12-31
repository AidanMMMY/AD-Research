"""Fixed 000001.SZ sensitivity check, no write mode and no signal replay."""

import json
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select, text

from app.data.adjustment_quality import check_bars
from app.data.indicators.market_config import get_market_config
from app.models.etf import ETFIndicator
from app.models.etl import Signal
from app.models.scoring import ETFScore
from app.services.ashare_archive import Bar, SessionLocal
from scripts.audit_archive_interior import TARGETS, _load, audit

KEY = "000001.SZ:2020"
DIGEST = "d3996897d911853852dbb954b55a37fa51f2cf1847fd98e20889de1ecd58e721"
START, END = date(2025, 1, 2), date(2026, 12, 31)


def project(prices):
    """Sensitivity at one common factor base, with actual quote-count windows."""
    cfg = get_market_config("A股")
    days = sorted(prices)
    basis = prices[days[-1]][1]
    adjusted = [prices[d][0] * prices[d][1] / basis for d in days]
    values = {}
    for i, day in enumerate(days):
        if day < TARGETS[0]:
            continue
        row = {}
        for window in cfg.ma_windows:
            if i + 1 >= window:
                mean = sum(adjusted[i - window + 1 : i + 1]) / window
                row[f"ma{window}"] = mean.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        for label, window in cfg.return_windows.items():
            if i >= window:
                change = adjusted[i] / adjusted[i - window] - 1
                row[label] = change.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        values[day] = row
    return values


def compare(before, after, stored):
    stats = {}
    changed = set()
    for d, row in before.items():
        for k, old in row.items():
            new = after[d][k]
            if old == new:
                continue
            changed.add(d)
            counts = stats.setdefault(k, Counter())
            actual = stored.get(d, {}).get(k)
            if actual is None:
                counts["missing"] += 1
            elif actual == old:
                counts["matches_before"] += 1
            elif actual == new:
                counts["matches_after"] += 1
            else:
                counts["other"] += 1
    return changed, stats


def impact(db):
    admission = audit(db, KEY)
    if (
        admission["sha256"] != DIGEST
        or admission["eligible_quotes"] != 5
        or admission["eligible_null_fills"] != 10
        or any(
            set(v["nulls_with_source"]) != {"pe", "turnover_rate"}
            for r in admission["runs"]
            for v in r["valuation"].values()
        )
    ):
        raise ValueError("changed_admission")
    job, _, quotes, _, _ = _load(db, KEY)
    bars = list(
        db.scalars(
            select(Bar)
            .where(Bar.etf_code == job.code, Bar.trade_date.between(START, END))
            .order_by(Bar.trade_date)
        )
    )
    if (
        not bars
        or bars[-1].trade_date != END
        or any(
            b.is_synthetic or not b.adj_factor or b.adj_factor <= 0 or not b.close or b.close <= 0
            for b in bars
        )
    ):
        raise ValueError("invalid_control_series")
    check_bars(bars)
    prices = {b.trade_date: (b.close, b.adj_factor) for b in bars}
    fills = {d: (quotes[d]["close"], quotes[d]["adj_factor"]) for d in TARGETS}
    old, new = project(prices), project(prices | fills)
    stored = {
        r["trade_date"]: r
        for r in db.execute(
            select(ETFIndicator.__table__).where(
                ETFIndicator.etf_code == job.code, ETFIndicator.trade_date.between(TARGETS[0], END)
            )
        ).mappings()
    }
    changed, stats = compare(old, new, stored)
    results = {}
    for model in (ETFScore, Signal):
        grouped = dict(
            db.execute(
                select(model.trade_date, func.count())
                .where(model.etf_code == job.code, model.trade_date.between(TARGETS[0], END))
                .group_by(model.trade_date)
            ).all()
        )
        results[model.__tablename__] = {
            "total": sum(grouped.values()),
            "on_target_date": {str(d): grouped[d] for d in TARGETS if d in grouped},
            "on_sensitive_date": sum(grouped.get(d, 0) for d in changed),
        }
    return {
        "write_allowed": False,
        "observed_dates": len(old),
        "indicator_dates": len(stored),
        "sensitive_dates": len(changed),
        "metrics": stats,
        "downstream": results,
        "other_missing_frozen_dates": len(
            {d for d in quotes if d >= START} - prices.keys() - fills.keys()
        ),
    }


if __name__ == "__main__":
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='4s'"))
        with db.no_autoflush:
            print(json.dumps(impact(db)))
