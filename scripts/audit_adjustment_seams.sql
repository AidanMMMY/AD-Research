-- Read-only. psql -X -Atq -f scripts/audit_adjustment_seams.sql
-- Restrict output to a private local file. Each line is market, type, symbol,
-- coverage, invalid count, factor changes, changes below one, candidate pairs.
-- Includes suspensions and valid splits. Not an authorization to overwrite.
-- Stop on error. Each SELECT uses its own bounded read-only transaction.
\set ON_ERROR_STOP on
SET default_transaction_read_only = on;
SET statement_timeout='6s';
SET max_parallel_workers_per_gather=0;
SET lock_timeout='1s';
SET work_mem='6MB';
WITH ids AS (
 SELECT code, (row_number() over (order by code)-1)/12 AS batch FROM etf_info
)
SELECT format($scan$
SELECT i.market, i.instrument_type, i.code, count(*) filter(where d is not null), min(d), max(d),
 count(*) filter(where f<=0 or f is null and d is not null),
 count(*) filter(where f<>p),
 count(*) filter(where f<>p and f<1),
 string_agg(concat_ws(',',d,prev_day,c,b,f,p,coalesce(pc::text,''),coalesce(synthetic,false)), ';' order by d)
 filter(where (f>0 and p>0 and (f > 1.15*p or f < 0.85*p or
 (d in (date '2022-10-25', date '2025-01-02') and f<>p) or
 (prev_day<date '2022-10-25' and d>date '2022-10-25' and f<>p) or
 (prev_day<date '2025-01-02' and d>date '2025-01-02' and f<>p))))
FROM etf_info i LEFT JOIN LATERAL (
 SELECT trade_date d,lag(trade_date) over days prev_day, close c, lag(close) over days b,adj_factor f,
 lag(adj_factor) over days p,pre_close pc,is_synthetic synthetic
 FROM instrument_daily_bar b WHERE b.etf_code=i.code
 WINDOW days as (order by trade_date)
) x ON true
WHERE i.code between %L and %L
GROUP BY i.code,i.instrument_type,i.market;
$scan$,min(code),max(code)) || 'select pg_sleep(0.18);'
FROM ids GROUP BY batch ORDER BY batch
\gexec
