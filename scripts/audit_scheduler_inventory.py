"""Read-only. Pipe into python -B - in the running backend, save stdout as CSV.

One row per current registration. Counts from shared writers must never be
attributed to individual triggers or summed across routes. No callback arguments,
log messages, business payloads, user identifiers or generated job names.
"""

import csv
import json
import sys
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

CN = ZoneInfo("Asia/Shanghai")
PREFIX = "ad_research:scheduler:"
ALIASES = {
    "a_stock_fundamental_etl": "a_stock_fundamental",
    "a_stock_discovery": "a_share_stock_discovery",
    "futures_contracts_refresh": "futures_contract_discovery",
    "sw_industry_index_refresh": "sw_industry_index_return",
}
SHARED = {
    "a_share_indicator_fallback": "indicator_calculation",
    "close_score_calculation": "score_calculation",
    "a_share_close_reconciliation": "a_share_daily_etl a_stock_daily_etl etf_close_repair",
    **{f"etf_holdings_quarterly_{d}": "etf_holdings" for d in ("4_20", "8_30", "10_25")},
}
# Follow-up evidence paths, never claims that a specific callback wrote the data.
FOLLOW_UP = {
    "ashare_archive": "ashare_archive_batch",
    "discovery_editions_weekly": "discovery_edition",
    "forum_auto_discussion": "agent_forum_topic / agent_forum_entry",
    "shfe_metal_close": "MetalObservation",
    "report_delivery": "report_delivery",
    "product_updates_weekly": "run_product_updates",
    "research_reminders": "run_research_reminders",
    "research_summarize": "run_summarize_pending_reports",
    "paper_trade_auto": "run_paper_trade_auto",
    "paper_trade_market_update": "run_paper_trade_market_update",
    "weekly_pool_reports": "run_weekly_pool_reports",
    "news_article_categorization_1m": "news_article.sentiment_processed_at",
    "news_sentiment_backfill_6h": "news_article.sentiment_processed_at",
    "us_profile_pilot": "ETFInfo.us_profile",
    "scheduler_heartbeat": "ad_research:scheduler:heartbeat",
    "purge_user_activity": "user_activity",
    "cleanup_stuck_etl_jobs": "etl_log",
    "monthly_opportunity_radar": "opportunity_edition",
    "quarterly_opportunity_radar": "opportunity_edition",
    "weekly_opportunity_radar": "opportunity_edition",
}
EVENTS = ("submitted", "returned", "raised", "busy", "missed")
FIELDS = ("runs", "failed", "partial", "skipped", "positive")


def build(jobs, events, logs, asof):
    shared_writers = set(" ".join(SHARED.values()).split())
    for job in sorted(jobs, key=lambda j: j["id"]):
        tag = job["id"]
        alias = ALIASES.get(tag, tag)
        shared = SHARED.get(tag)
        detail = logs.get(alias, {})
        target = shared or ""
        row = {
            "job": tag,
            "asof_cn": asof.isoformat(timespec="seconds"),
            "next_cn": datetime.fromisoformat(job["next_run_time"]).astimezone(CN).isoformat()
            if job.get("next_run_time")
            else "",
            "writer": alias,
            "trace": FOLLOW_UP.get(tag, ""),
            "scope": "shared" if tag in shared_writers else "alias" if alias != tag else "same_id",
            "related_only": target if shared else "",
            "related_runs_7d": sum(logs.get(n, {}).get("runs", 0) for n in shared.split())
            if shared
            else "",
        }
        for event in EVENTS:
            row[event] = int(events.get(f"{tag}:{event}", 0))
        for col in FIELDS:
            row[col + "_7d"] = detail.get(col, 0)
            row[col + "_today"] = detail.get(col + "_today", 0)
        flags = []
        if row["raised"] or row["missed"] or row["busy"]:
            flags.append("scheduler_event")
        if row["submitted"] != row["returned"] + row["raised"] + row["missed"]:
            flags.append("check_boundary")
        if not row["submitted"]:
            flags.append("no_submit_today")
        if not detail:
            flags.append("related_only" if shared else "no_log_7d")
        else:
            if row["failed_7d"]:
                flags.append("failure_today" if row["failed_today"] else "prior_failure")
            if row["partial_today"]:
                flags.append("partial_today")
            if not row["positive_7d"]:
                flags.append("no_positive_7d")
            if row["runs_today"] and row["runs_today"] == row["skipped_today"]:
                flags.append("only_skips_today")
            elif row["runs_today"] and not row["positive_today"]:
                flags.append("no_positive_today")
        row["observations"] = "|".join(flags) or "observed"
        yield row


def main():
    from sqlalchemy import text

    from app.core.database import SessionLocal
    from app.core.redis_client import get_redis_client

    client = get_redis_client()
    jobs = json.loads(client.get(PREFIX + "jobs") or "[]")
    if not jobs or not client.exists(PREFIX + "heartbeat"):
        raise SystemExit("live scheduler inventory unavailable")
    asof = datetime.now(UTC).astimezone(CN)
    day = asof.replace(hour=0, minute=0, second=0, microsecond=0)
    events = client.hgetall(PREFIX + "activity:" + str(day.date()))
    if not events:
        raise SystemExit("no scheduler activity snapshot")
    tests = {
        "runs": "true",
        "failed": "status='failed'",
        "partial": "status='partial'",
        "skipped": "status='skipped'",
        "positive": "records_count > 0",
    }
    columns = ", ".join(
        f"count(*) filter (where {condition}{extra}) as {col}{suffix}"
        for col, condition in tests.items()
        for suffix, extra in (("", ""), ("_today", " and start_time >= :day"))
    )
    with SessionLocal() as db:
        db.execute(text("set transaction read only"))
        db.execute(text("set local statement_timeout = '5s'"))
        query = text(
            f"select job_name, {columns} from etl_log where start_time >= :since "
            "and start_time < :asof group by job_name"
        )
        logs = {
            r["job_name"]: r
            for r in db.execute(
                query, {"since": asof - timedelta(days=7), "day": day, "asof": asof}
            ).mappings()
        }
    rows = list(build(jobs, events, logs, asof))
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    main()
