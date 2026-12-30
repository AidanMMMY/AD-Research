"""Aggregate evidence only. Run python -m scripts.audit_fund_gaps START END.

Shanghai dates bound the flow rows and scheduler receipts (at most 45 days).
Stored disclosures and US profiles are inventories at audit time, never historical
snapshots. No HTTP, Redis, account, order, holding member or issuer output.
"""

import argparse
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.calendar import get_trading_dates, previous_trading_day
from app.core.database import SessionLocal
from app.services.venues import PILOT

SH = ZoneInfo("Asia/Shanghai")


def session_pairs(start: date, end: date):
    if not 0 <= (end - start).days < 45:
        raise ValueError("Select 1–45 calendar days")
    pairs = [(day, previous_trading_day(day)) for day in get_trading_dates(start, end)]
    if any(prior is None for _, prior in pairs):
        raise ValueError("Missing prior calendar session")
    return pairs


# Keep missing sessions even if no flow rows exist. Never use LAG over a sparse table.
FLOW = """
WITH sessions(day,prior) AS (VALUES {values_clause}), runs AS (
  SELECT s.day, s.prior, f.ts_code, f.price, f.net_value, f.shares_outstanding AS shares,
         f.shares_change AS delta, f.inferred_net_inflow AS estimate,
         p.shares_outstanding AS base, p.ts_code IS NOT NULL AS prior_row,
         EXISTS (SELECT 1 FROM etf_corporate_action a WHERE a.etf_code=f.ts_code
           AND a.action_date>s.prior AND a.action_date<=s.day
           AND a.action_type IN ('split','reverse_split')) AS unit_change
  FROM sessions s LEFT JOIN etf_fund_flow f ON f.trade_date=s.day
  LEFT JOIN etf_fund_flow p ON p.ts_code=f.ts_code AND p.trade_date=s.prior
), checked AS (
  SELECT *, shares>0 AND base>0 AND NOT unit_change AND price>0 AS comparable FROM runs
)
SELECT day, prior, count(ts_code) AS stored, count(net_value) AS nav,
       count(ts_code)-count(shares) AS missing_shares,
       count(*) FILTER (WHERE shares<=0) AS invalid_shares,
       count(*) FILTER (WHERE shares>0 AND NOT prior_row) AS no_previous_row,
       count(*) FILTER (WHERE shares>0 AND prior_row AND (base IS NULL OR base<=0)) AS no_base,
       count(*) FILTER (WHERE unit_change) AS registered_unit_changes,
       count(*) FILTER (WHERE comparable) AS comparable, count(estimate) AS estimates,
       count(estimate) FILTER (WHERE comparable IS NOT TRUE) AS unsupported_estimates,
       count(*) FILTER (WHERE comparable AND estimate IS NULL) AS missing_estimates,
       count(*) FILTER (WHERE comparable AND estimate IS NOT NULL
          AND (delta IS NULL OR abs(delta-(shares-base))>0.01
               OR abs(estimate-(shares-base)*price)>0.01)) AS mismatches
FROM checked GROUP BY day,prior ORDER BY day
"""

# A changed cumulative factor can also reflect a dividend or a vendor correction.
GAPS = """
WITH sessions(day,prior) AS (VALUES {values_clause})
SELECT CASE WHEN f.ts_code LIKE '%.SH' THEN 'SH' WHEN f.ts_code LIKE '%.SZ' THEN 'SZ'
            ELSE 'other' END AS venue,
       count(*) AS missing, count(DISTINCT f.ts_code) AS funds,
       count(b.etf_code) AS same_day_bars, count(b.shares_outstanding) AS bar_shares,
       count(h.etf_code) AS factor_history, count(p.adj_factor) FILTER
         (WHERE b.adj_factor IS NOT NULL) AS paired_bar_factors,
       count(*) FILTER (WHERE b.adj_factor<>p.adj_factor) AS factor_changes,
       max(s.day) FILTER (WHERE b.adj_factor<>p.adj_factor) AS last_factor_change
FROM sessions s JOIN etf_fund_flow f ON f.trade_date=s.day
LEFT JOIN instrument_daily_bar b ON b.etf_code=f.ts_code AND b.trade_date=s.day AND NOT b.is_synthetic
LEFT JOIN instrument_daily_bar p ON p.etf_code=f.ts_code AND p.trade_date=s.prior AND NOT p.is_synthetic
LEFT JOIN adj_factor_history h ON h.etf_code=f.ts_code AND h.trade_date=s.day
WHERE f.shares_outstanding IS NULL GROUP BY 1 ORDER BY 1
"""


def flow_rows(db, pairs, query=FLOW):
    if not pairs:
        return []
    args = {}
    slots = []
    for i, (day, prior) in enumerate(pairs):
        slots.append(f"(:day{i},:prior{i})")
        args[f"day{i}"], args[f"prior{i}"] = day, prior
    return rows(db, query.format(values_clause=",".join(slots)), args)


# Cross-check legacy estimates only. Never replace a missing prior with this older base.
LEGACY = """
WITH sessions(day,prior) AS (VALUES {values_clause}), unsupported AS (
  SELECT s.day, s.prior, f.ts_code, f.shares_outstanding, f.price,
         f.shares_change, f.inferred_net_inflow
  FROM sessions s JOIN etf_fund_flow f ON f.trade_date=s.day
  LEFT JOIN etf_fund_flow prior ON prior.ts_code=f.ts_code AND prior.trade_date=s.prior
  WHERE f.inferred_net_inflow IS NOT NULL AND prior.shares_outstanding IS NULL
)
SELECT f.day,f.prior,p.trade_date AS older_base,count(*) AS estimates,
       count(*) FILTER (WHERE f.inferred_net_inflow<>0) AS nonzero,
       count(*) FILTER (WHERE abs(f.shares_change-(f.shares_outstanding-p.shares_outstanding))<=0.01
         AND abs(f.inferred_net_inflow-(f.shares_outstanding-p.shares_outstanding)*f.price)<=0.01)
         AS matches_older_base
FROM unsupported f LEFT JOIN etf_fund_flow p ON p.ts_code=f.ts_code
  AND p.trade_date=(SELECT max(h.trade_date) FROM etf_fund_flow h
       WHERE h.ts_code=f.ts_code AND h.trade_date<f.prior AND h.shares_outstanding>0)
GROUP BY f.day,f.prior,p.trade_date ORDER BY 1,3
"""

NEW_HOLDINGS = """
SELECT CAST(created_at AT TIME ZONE 'Asia/Shanghai' AS date) AS created_day,
       CASE WHEN source IN ('eastmoney_f10','tushare','akshare','cninfo') THEN source
            ELSE 'other' END AS channel,
       count(*) AS new_rows,count(DISTINCT (etf_code,snapshot_date)) AS affected_baskets,
       min(snapshot_date) AS first_report, max(snapshot_date) AS last_report
FROM etf_holding WHERE created_at>=:start AND created_at<:stop GROUP BY 1,2 ORDER BY 1,2
"""

HOLDINGS = """
WITH baskets AS (
  SELECT etf_code,snapshot_date,
         string_agg(DISTINCT src,',' ORDER BY src) AS sources,
         bool_or(holdings_as_of_date IS DISTINCT FROM snapshot_date) AS date_conflict,
         count(*) AS members, count(DISTINCT coalesce(source,'')) AS n
  FROM (SELECT etf_code,snapshot_date,holdings_as_of_date,source,
         CASE WHEN source IN ('eastmoney_f10','tushare','akshare','cninfo') THEN source
              ELSE 'other' END AS src FROM etf_holding) h GROUP BY 1,2
)
SELECT sources,count(*) AS baskets, count(*) FILTER (WHERE date_conflict) AS date_conflicts,
       count(*) FILTER (WHERE n>1) AS mixed, count(*) FILTER (WHERE members>10) AS over_ten
FROM baskets GROUP BY sources ORDER BY sources
"""

RECEIPTS = """
SELECT start_time AT TIME ZONE 'Asia/Shanghai' AS started,job_name,status,records_count AS operations,
       CASE WHEN source IN ('akshare','tushare') THEN source END AS job_source,
       extra_data->'basket_conflicts'->>'existing_origin' AS existing_origin,
       extra_data->'etf_coverage'->>'shares' AS run_shares,
       extra_data->'dated_inputs'->>'fund_share_current' AS fund_share_current,
       extra_data->'dated_inputs'->>'nav_previous' AS nav_previous,
       extra_data->'per_source'->'fund_share'->>'date' AS share_date,
       extra_data->'per_source'->'fund_share'->>'missing_after' AS share_missing_after
FROM etl_log WHERE start_time>=:start AND start_time<:stop
  AND job_name IN ('etf_holdings','etf_missing_shares','etf_shares_previous','fund_flow_daily',
                   'us_profile_rotation','us_profile_pilot')
ORDER BY start_time LIMIT 256
"""

US = """
WITH snapshot AS (
  SELECT e.instrument_type, e.currency, e.market_cap, e.us_profile->>'kind' AS kind,
         e.us_profile->>'source' AS src, e.us_profile->>'issuer'=reviewed.issuer AS issuer_match,
         reviewed.kind AS expected,
         (e.us_profile->>'quote_at')::timestamptz AS quoted,
         (e.us_profile->>'observed_at')::timestamptz AS observed,
         (e.us_profile->>'price_usd')::numeric AS price,
         (e.us_profile->>'market_cap_usd')::numeric AS direct,
         (e.us_profile->>'shares_outstanding')::numeric AS shares
  FROM etf_info e LEFT JOIN jsonb_to_recordset(CAST(:directory AS jsonb))
    AS reviewed(code text,kind text,issuer text) ON reviewed.code=e.code
  WHERE e.status='active' AND e.market='US'
)
SELECT instrument_type,expected,kind,src,currency,count(*) AS instruments,
       count(market_cap) AS displayed_caps, count(shares) AS profiles_with_shares,
       count(*) FILTER (WHERE kind IS NOT NULL AND (issuer_match IS NOT TRUE
            OR kind IS DISTINCT FROM expected OR currency IS DISTINCT FROM 'USD')) AS identity_flags,
       count(*) FILTER (WHERE expected='ADS' AND
            (shares IS NOT NULL OR market_cap IS NOT NULL OR direct IS NOT NULL)) AS ads_basis_flags,
       count(*) FILTER (WHERE kind='COMMON' AND
          (market_cap IS DISTINCT FROM direct OR (direct>0 AND price>0 AND shares>0) IS NOT TRUE
            OR abs(shares*price/nullif(direct,0)-1)>0.02)) AS common_basis_flags,
       max(round(abs(shares*price/nullif(direct,0)-1),8)) AS max_relative_difference,
       count(*) FILTER (WHERE quoted IS NOT NULL AND (observed<quoted
          OR observed>current_timestamp OR current_timestamp-quoted>interval '5 days')) AS time_flags,
       min(quoted AT TIME ZONE 'UTC') AS first_quote_utc,
       max(quoted AT TIME ZONE 'UTC') AS last_quote_utc
FROM snapshot GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5
"""


def rows(db, sql, args=None):
    return [dict(row) for row in db.execute(text(sql), args or {}).mappings()]


def audit(db, start: date, end: date):
    pairs = session_pairs(start, end)
    db.execute(text("SET TRANSACTION READ ONLY"))
    db.execute(text("SET LOCAL statement_timeout = '6s'"))
    now = db.scalar(text("SELECT current_timestamp"))
    if end > now.astimezone(SH).date():
        raise ValueError("Cannot audit future sessions")
    directory = [
        {"code": code, "kind": r["kind"], "issuer": r["name"]}
        for code, r in PILOT["instruments"].items()
    ]
    period = {
        "start": datetime.combine(start, time.min, SH),
        "stop": datetime.combine(end + timedelta(days=1), time.min, SH),
    }
    logs = rows(db, RECEIPTS, period)
    days = flow_rows(db, pairs)
    flagged = [(row["day"], row["prior"]) for row in days if row["unsupported_estimates"]]
    return {
        "read_at": now.astimezone(SH).isoformat(),
        "sessions": days,
        "nonadjacent_checks_only": flow_rows(db, flagged, LEGACY),
        "holding_inserts": rows(db, NEW_HOLDINGS, period),
        "missing_share_evidence": flow_rows(db, pairs, GAPS),
        "receipts_shanghai": logs,
        "receipts_limit_reached": len(logs) >= 256,
        "inventory_at_read": {
            "stored_baskets": rows(db, HOLDINGS),
            "registered_actions": db.scalar(text("SELECT count(*) FROM etf_corporate_action")),
            "directory_date": PILOT["as_of"],
            "us": rows(db, US, {"directory": json.dumps(directory)}),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    args = parser.parse_args()
    with SessionLocal() as db:
        print(json.dumps(audit(db, args.start, args.end), default=str, ensure_ascii=False))
