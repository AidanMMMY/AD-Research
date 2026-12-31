"""Read-only ETF gap cohorts and bounded split audit. No supplier or write path.

Run python -m scripts.audit_etf_pairing START END (1–14 calendar days).
Masked replay is an in-memory consistency check, not evidence of source coverage.
"""

import argparse
import json
import re
from collections import Counter
from datetime import date
from decimal import Decimal
from itertools import groupby
from zoneinfo import ZoneInfo

from sqlalchemy import text

# Different cutoffs, independently confirmed by both notices linked in the ledger.
REGISTER = date(2025, 8, 1)
EX_DATE = date(2025, 8, 4)
CODE = "512000.SH"
ETF = re.compile(r"(?:5[0-9]{5}\.SH|1[0-9]{5}\.SZ)")
SH = ZoneInfo("Asia/Shanghai")

SEAMS = """
SELECT b.trade_date, b.close, b.adj_factor, b.is_synthetic,
       h.adj_factor AS history, h.source, f.net_value, f.shares_outstanding,
       (SELECT count(*) FROM etf_corporate_action a
         WHERE a.etf_code=b.etf_code AND a.action_date=b.trade_date
         AND a.action_type IN ('split','reverse_split')) AS actions
FROM instrument_daily_bar b
LEFT JOIN adj_factor_history h ON h.etf_code=b.etf_code AND h.trade_date=b.trade_date
LEFT JOIN etf_fund_flow f ON f.ts_code=b.etf_code AND f.trade_date=b.trade_date
WHERE b.etf_code=:code AND b.trade_date BETWEEN :start AND :end ORDER BY b.trade_date
"""

PAIR = """
SELECT f.ts_code AS code, i.instrument_type AS kind, f.trade_date AS day, f.price,
       f.shares_outstanding AS shares,
       f.shares_change AS delta, f.inferred_net_inflow AS estimate, f.net_value AS nav,
       p.ts_code AS prior_row, p.trade_date AS prior_date, p.shares_outstanding AS base,
       b.close, b.shares_outstanding AS bar_shares,
       b.adj_factor AS factor, bp.adj_factor AS prior_factor,
       (SELECT count(*) FROM etf_corporate_action a
        WHERE a.etf_code=f.ts_code AND a.action_date BETWEEN :prior AND :day
          AND a.action_type IN ('split','reverse_split')) AS actions
FROM etf_fund_flow f
LEFT JOIN etf_info i ON i.code=f.ts_code
LEFT JOIN etf_fund_flow p ON p.ts_code=f.ts_code AND p.trade_date=:prior
LEFT JOIN instrument_daily_bar b ON b.etf_code=f.ts_code
    AND b.trade_date=f.trade_date AND NOT b.is_synthetic
LEFT JOIN instrument_daily_bar bp ON bp.etf_code=f.ts_code
    AND bp.trade_date=:prior AND NOT bp.is_synthetic
WHERE f.trade_date=:day ORDER BY f.ts_code
"""


def positive(number):
    return (
        isinstance(number, (Decimal, int, float))
        and not isinstance(number, bool)
        and Decimal(str(number)).is_finite()
        and number > 0
    )


def seams(rows):
    """Audit the observed series. Never infer a factor from prices or NAV."""
    bars = {r["trade_date"]: dict(r) for r in rows}
    if len(rows) != len(bars):
        raise ValueError("Duplicate split date")
    changes = []
    for day in (date(2024, 12, 31), date(2025, 1, 2), REGISTER, EX_DATE):
        changes.append(bars.get(day, {"trade_date": day, "missing": True}))
    segments = []
    for factor, segment in groupby(rows, key=lambda r: r["adj_factor"]):
        part = list(segment)
        segments.append(
            {
                "first": part[0]["trade_date"],
                "last": part[-1]["trade_date"],
                "factor": factor,
                "bars": len(part),
                "history_agrees": sum(
                    positive(factor) and factor == r["history"] and bool(r["source"]) for r in part
                ),
                "synthetic": sum(bool(r["is_synthetic"]) for r in part),
            }
        )
    before, after = bars.get(REGISTER), bars.get(EX_DATE)
    check = "missing_observations"
    if (
        before
        and after
        and all(
            not r["is_synthetic"] and positive(r["adj_factor"]) and positive(r["close"])
            for r in (before, after)
        )
    ):
        # This tests a pure 1:2 split in a cumulative-multiplier series only.
        # Even agreement does not establish the history or rule out other events.
        check = (
            "split_only_consistent"
            if after["adj_factor"] == 2 * before["adj_factor"]
            else "split_only_inconsistent"
        )
    return {"code": CODE, "segments": segments, "anchors": changes, "split_check": check}


def cohort(row):
    if row["shares"] is None:
        if not row["prior_row"]:
            return "missing_no_prior_row"
        if not positive(row["base"]):
            return "missing_no_prior_value"
        return "missing_with_base"
    if not positive(row["shares"]):
        return "invalid"
    if not row["prior_row"]:
        return "present_no_prior_row"
    if not positive(row["base"]):
        return "present_no_prior_value"
    return "both_present"


def guard(row):
    """Conservative review queue. A stable factor alone cannot prove no split."""
    if row["kind"] != "ETF" or not ETF.fullmatch(row["code"]):
        return "identity"
    if row["actions"] or (row["code"] == CODE and row["day"] in (REGISTER, EX_DATE)):
        return "action_window"
    if not positive(row["factor"]) or not positive(row["prior_factor"]):
        return "factor_unknown"
    if row["factor"] != row["prior_factor"]:
        return "factor_changed"
    if not positive(row["price"]) or row["price"] != row["close"]:
        return "price_unverified"
    if row["prior_row"] != row["code"] or not positive(row["base"]):
        return "no_base"
    return "needs_action_coverage"


def preview(row, snapshot, *, action_clear=False):
    """Dry run on exact normalized share units. Does not query upstream or apply changes."""
    from app.core.calendar import previous_trading_day

    if row["shares"] is not None or row["delta"] is not None or row["estimate"] is not None:
        return "occupied", None
    pairs = [
        s["shares_outstanding"]
        for s in snapshot
        if s["ts_code"] == row["code"] and s["trade_date"] == row["day"]
    ]
    if not pairs:
        return "no_exact_source", None
    if not all(positive(n) for n in pairs) or len(set(pairs)) != 1:
        return "invalid_or_conflicting", None
    shares = pairs[0]
    if row["bar_shares"] is not None and row["bar_shares"] != shares:
        return "bar_conflict", None
    reason = guard(row)
    if reason != "needs_action_coverage" or action_clear is not True:
        return reason, None
    if row["prior_date"] is None or row["prior_date"] != previous_trading_day(row["day"]):
        return "stale_base", None
    delta = Decimal(str(shares)) - Decimal(str(row["base"]))
    return "isolated_only", (shares, delta, delta * Decimal(str(row["price"])))


def summarize(rows, day, prior):
    if len({r["code"] for r in rows}) != len(rows) or any(r["day"] != day for r in rows):
        raise ValueError("Unexpected dates or duplicate fund/day")
    missing = [r for r in rows if r["shares"] is None]
    checks = Counter()
    for row in rows:
        if cohort(row) != "both_present" or row["estimate"] is None:
            if row["estimate"] is not None:
                checks["unsupported"] += 1
            continue
        # Simulate an independently cleared action window ONLY in masked replay.
        masked = dict(row, shares=None, delta=None, estimate=None)
        reason, values = preview(
            masked,
            [{"ts_code": row["code"], "trade_date": day, "shares_outstanding": row["shares"]}],
            action_clear=True,
        )
        if values is None:
            checks["held_" + reason] += 1
        elif values[1:] == (row["delta"], row["estimate"]):
            checks["reproduced"] += 1
        else:
            checks["different"] += 1
    return {
        "day": day,
        "prior": prior,
        "rows": len(rows),
        "cohorts": Counter(cohort(r) for r in rows),
        "missing": len(missing),
        "missing_by_venue": Counter(r["code"][-2:] for r in missing),
        "missing_with_bar_shares": sum(positive(r["bar_shares"]) for r in missing),
        "missing_with_nav": sum(positive(r["nav"]) for r in missing),
        "missing_checks": Counter(guard(r) for r in missing),
        "factor_change_examples": [r["code"] for r in rows if guard(r) == "factor_changed"][:8],
        "estimates": sum(r["estimate"] is not None for r in rows),
        "masked_replay": checks,
    }


def audit(db, start, end):
    from app.core.calendar import get_trading_dates, previous_trading_day

    if not 0 <= (end - start).days < 14:
        raise ValueError("Select 1–14 calendar days")
    db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    db.execute(text("SET LOCAL statement_timeout = '4s'"))
    db.execute(text("SET LOCAL lock_timeout = '1s'"))
    db.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))
    now = db.scalar(text("SELECT current_timestamp")).astimezone(SH)
    if end > now.date():
        raise ValueError("Future end")
    result = []
    for day in get_trading_dates(start, end):
        prior = previous_trading_day(day)
        if not prior:
            raise ValueError("No prior calendar session")
        rows = db.execute(text(PAIR), {"day": day, "prior": prior}).mappings().all()
        result.append(summarize(rows, day, prior))
    bars = (
        db.execute(
            text(SEAMS),
            {
                "code": CODE,
                "start": date(2024, 12, 31),
                "end": EX_DATE,
            },
        )
        .mappings()
        .all()
    )
    return {"read_at": now, "sessions": result, "separate_split_audit": seams(bars)}


if __name__ == "__main__":
    from app.core.database import SessionLocal

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    args = parser.parse_args()
    with SessionLocal() as db:
        print(json.dumps(audit(db, args.start, args.end), default=str))
