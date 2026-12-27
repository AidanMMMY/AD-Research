"""Read-only reconciliation of disclosure amounts against same-session signals.

Run python -m scripts.audit_lhb_evidence 2026-12-25. Report one date at a time.
Compares independent captures, not proof of what was available to an earlier job.
"""

import argparse
import json
from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.data.lhb import check_amounts, compare_daily, disclosure_window
from app.models.fund_flow import FlowSignal
from app.models.microstructure import LhbRecord


def audit(db, day: date) -> dict:
    rows = list(db.scalars(select(LhbRecord).where(LhbRecord.trade_date == day)))
    counts = Counter()
    daily = defaultdict(set)
    codes = set()
    for row in rows:
        codes.add(row.ts_code)
        window = disclosure_window(row.reason)
        counts[window] += 1
        pct, check = check_amounts(row)
        counts[check] += 1
        if pct is not None:
            counts["verified_pct"] += 1
        if window == "daily" and row.lhb_net_amount is not None:
            daily[row.ts_code].add(row.lhb_net_amount)
    unambiguous = {k for k, v in daily.items() if len(v) == 1}
    results = {"v2": Counter(), "legacy_or_unknown": Counter()}
    signal_codes = set()
    signals = select(
        FlowSignal.ts_code, FlowSignal.lhb_net_buy, FlowSignal.score_breakdown
    ).where(FlowSignal.trade_date == day, FlowSignal.lhb_net_buy.is_not(None))
    for code, value, breakdown in db.execute(signals):
        signal_codes.add(code)
        v2 = isinstance(breakdown, dict) and breakdown.get("method_version") == 2
        group = results["v2" if v2 else "legacy_or_unknown"]
        group[compare_daily(value, daily[code] if code in codes else None)] += 1
    return {
        "date": day.isoformat(),
        "disclosures": len(rows),
        "disclosure_codes": len(codes),
        "row_counts_nonexclusive": dict(counts),
        "unique_daily_amount_codes": len(unambiguous),
        "daily_without_signal_amount": len(unambiguous - signal_codes),
        "signal_amount_codes": len(signal_codes),
        "signal_comparison": {k: dict(c) for k, c in results.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    args = parser.parse_args()
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout = '4s'"))
        print(json.dumps(audit(session, args.day), sort_keys=True))
