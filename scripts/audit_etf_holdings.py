"""Read-only ETF scope audit. Run python -m scripts.audit_etf_holdings.

Inspect all stored disclosures, then separately count the active mainland
universe after structural exclusions. No external calls or position details.
The totals refer to records on hand, not a point-in-time market backtest.
"""

import json
from collections import Counter
from datetime import date, datetime
from itertools import groupby
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.models.etf import ETFHolding, ETFHoldingUnavailable, ETFInfo
from app.services.holding_evidence import comparison_issues, snapshot_evidence

SOURCES = {"eastmoney_f10", "tushare", "akshare", "cninfo"}
NAV_SOURCES = {"eastmoney_f10", "akshare"}


def audit(db, today: date) -> dict:
    active = dict(
        db.execute(
            select(ETFInfo.code, ETFInfo.inception_date).where(
                ETFInfo.market == "A股",
                ETFInfo.instrument_type == "ETF",
                ETFInfo.status == "active",
            )
        ).all()
    )
    excluded = set(db.scalars(select(ETFHoldingUnavailable.etf_code)))
    eligible = set(active) - excluded
    rows = db.execute(
        select(
            ETFHolding.etf_code,
            ETFHolding.holdings_as_of_date,
            ETFHolding.snapshot_date,
            ETFHolding.source,
            ETFHolding.holding_code,
            ETFHolding.weight,
        )
        .order_by(ETFHolding.etf_code, ETFHolding.holdings_as_of_date.desc().nullslast())
        .execution_options(yield_per=512)
    )
    total = Counter()
    issues = Counter()
    sources = Counter()
    current = Counter()
    pair_issues = Counter()
    timing = Counter()
    for fund, batches in groupby(rows, key=lambda r: r.etf_code):
        latest = None
        total["funds"] += 1
        for index, (day, group) in enumerate(groupby(batches, key=lambda r: r.holdings_as_of_date)):
            items = list(group)
            total["rows"] += len(items)
            total["periods"] += 1
            evidence = snapshot_evidence(items, day)
            problems = evidence["quality_issues"]
            if day and day > today:
                problems.append("future_date")
            if day and active.get(fund) and active[fund] > day:
                problems.append("before_inception")
            issues.update(problems)
            if not problems:
                total["clean_periods"] += 1
            if fund not in eligible or not day:
                continue
            keys = {r.holding_code for r in items}
            if index == 0:
                latest = day, evidence, keys
                current["with_date"] += 1
                src = evidence["source"]
                if "mixed_sources" in problems:
                    sources["mixed"] += 1
                else:
                    sources[src if src in SOURCES else "other"] += 1
                if not problems:
                    current["clean"] += 1
                    if src in NAV_SOURCES and evidence["total_weight"] <= 1:
                        current["nav_candidate"] += 1
                if (day.month, day.day) not in ((3, 31), (6, 30), (9, 30), (12, 31)):
                    timing["non_quarter_end"] += 1
                    inception = active[fund]
                    if not inception:
                        timing["inception_unknown"] += 1
                    elif 0 <= (day - inception).days <= 30:
                        timing["within_30_days_of_inception"] += 1
            elif index == 1 and latest:
                newer, after, members = latest
                current["two_dates"] += 1
                conflicts = comparison_issues(evidence, after, day, newer, keys | members)
                pair_issues.update(conflicts)
                if not conflicts:
                    current["comparable"] += 1
    return {
        "as_of_beijing": today.isoformat(),
        "all_stored": dict(total),
        "period_issues_nonexclusive": dict(issues),
        "active_mainland": len(active),
        "excluded": len(active) - len(eligible),
        "eligible": len(eligible),
        "no_dated_snapshot": len(eligible) - current["with_date"],
        "eligible_latest": dict(current),
        "latest_sources": dict(sources),
        "latest_pair_issues_nonexclusive": dict(pair_issues),
        "latest_date_observations": dict(timing),
    }


if __name__ == "__main__":
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout = '5s'"))
        print(
            json.dumps(
                audit(session, datetime.now(ZoneInfo("Asia/Shanghai")).date()), sort_keys=True
            )
        )
