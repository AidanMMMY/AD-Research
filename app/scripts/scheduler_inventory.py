"""Read-only scheduler inventory. Run with python -m app.scripts.scheduler_inventory.

ETL aggregates belong to the named writer. Shared rows must never be summed
across triggers. Scheduler evidence is independent of successful persistence.
"""

import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.core.scheduler_activity import PREFIX

ALIASES = {
    "a_stock_discovery": "a_share_stock_discovery",
    "a_stock_fundamental_etl": "a_stock_fundamental",
    "futures_contracts_refresh": "futures_contract_discovery",
    "sw_industry_index_refresh": "sw_industry_index_return",
}
SHARED = {
    "close_score_calculation": ["score_calculation"],
    "score_calculation": ["score_calculation"],
    "a_share_indicator_fallback": ["indicator_calculation"],
    "indicator_calculation": ["indicator_calculation"],
    # The dated ETF repair runs first. A sufficiently complete snapshot skips
    # the full daily scan. These are possible writers, not additive totals.
    "a_share_close_reconciliation": [
        "etf_close_repair",
        "a_share_daily_etl",
        "a_stock_daily_etl",
    ],
    "etf_holdings": ["etf_holdings"],
}
SUMMARY = """
SELECT job_name, count(*) AS runs_7d,
 count(*) FILTER (WHERE status='failed') AS failed_7d,
 count(*) FILTER (WHERE status='partial') AS partial_7d,
 count(*) FILTER (WHERE status='skipped') AS skipped_7d,
 count(*) FILTER (WHERE start_time >= now() - interval '24 hours') AS runs_24h,
 count(*) FILTER (WHERE start_time >= now() - interval '24 hours' AND status='failed') AS failed_24h,
 sum(records_count) FILTER (WHERE start_time >= now() - interval '24 hours'
     AND status IN ('success','partial')) AS records_24h,
 max(start_time) AS last_start,
 max(start_time) FILTER (WHERE status IN ('success','partial') AND records_count>0) AS last_positive
FROM etl_log WHERE start_time >= now() - interval '7 days'
GROUP BY job_name
"""


def links(job_id):
    if job_id.startswith("etf_holdings_quarterly_"):
        return "shared", ["etf_holdings"]
    if job_id in SHARED:
        return "shared", SHARED[job_id]
    if job_id in ALIASES:
        return "alias", [ALIASES[job_id]]
    return "same_id", [job_id]


def report():
    now = datetime.now(UTC)
    r = get_redis_client()
    raw = r.get("ad_research:scheduler:jobs")
    ttl = r.ttl("ad_research:scheduler:heartbeat")
    if not raw or ttl <= 0:
        raise RuntimeError("No live scheduler snapshot")
    jobs = json.loads(raw)
    today = now.astimezone(ZoneInfo("Asia/Shanghai")).date()
    evidence = {}
    for offset in range(7):
        day = str(today - timedelta(days=offset))
        for field, value in r.hgetall(PREFIX + day).items():
            job, metric = field.rsplit(":", 1)
            evidence.setdefault(job, {}).setdefault(day, {})[metric] = int(value)
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='12s'"))
        etl = {row.job_name: dict(row._mapping) for row in db.execute(text(SUMMARY))}
    rows = []
    names = set()
    for job in jobs:
        job_id = job["id"]
        kind, writers = links(job_id)
        names.update(writers)
        rows.append(
            {
                "id": job_id,
                "next": job.get("next_run_time"),
                "relation": kind,
                "writers": writers,
                "activity_by_local_day": evidence.get(job_id),
            }
        )
    return {
        "sample_utc": now.isoformat(),
        "heartbeat_ttl": ttl,
        "jobs": rows,
        "writers": {name: etl.get(name) for name in sorted(names)},
    }


if __name__ == "__main__":
    print(json.dumps(report(), default=str))
