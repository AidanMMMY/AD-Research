-- PostgreSQL, read only. One row per closed UTC calendar day, newest first.
-- Denominator is TODAY's active CRYPTO catalog, not a historical constituent
-- list. No candle can mean retirement or not yet listed, not necessarily a gap.
-- A valid anchor does not certify the whole moving window or a past ranking.
WITH bounds AS (
    SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date - 1 AS last_day
), calendar AS (
    SELECT last_day - lag_days AS day
    FROM bounds CROSS JOIN generate_series(0, 150) AS days(lag_days)
), universe AS MATERIALIZED (
    SELECT code FROM etf_info WHERE market = 'CRYPTO' AND status = 'active'
), template AS (
    SELECT COUNT(*) AS defaults, CASE WHEN COUNT(*) = 1 THEN MIN(id) END AS id
    FROM score_template WHERE is_default
), candles AS MATERIALIZED (
    SELECT b.etf_code, b.trade_date,
           NOT b.is_synthetic AND b.low >= 0.0001 AND b.high <= 99999999.9999
           AND b.open BETWEEN b.low AND b.high AND b.close BETWEEN b.low AND b.high AS usable
    FROM instrument_daily_bar b JOIN universe u ON u.code = b.etf_code
    CROSS JOIN bounds
    WHERE b.trade_date BETWEEN last_day - 150 AND last_day
), observations AS (
    SELECT b.trade_date, COUNT(*) AS stored, COUNT(*) FILTER (WHERE b.usable) AS usable,
           COUNT(i.id) AS matched_indicator,
           COUNT(s.composite_score) AS matched_score
    FROM candles b
    CROSS JOIN template t
    LEFT JOIN etf_indicator i ON b.usable AND (i.etf_code,i.trade_date) = (b.etf_code,b.trade_date)
        AND (i.ma5 IS NULL OR i.ma5 > 0) AND (i.ma10 IS NULL OR i.ma10 > 0)
        AND (i.ma20 IS NULL OR i.ma20 > 0) AND (i.ma60 IS NULL OR i.ma60 > 0)
    LEFT JOIN etf_score s ON (s.etf_code,s.trade_date,s.template_id) = (i.etf_code,i.trade_date,t.id)
    GROUP BY b.trade_date
)
SELECT c.day, (SELECT COUNT(*) FROM universe) AS registered,
       COALESCE(o.stored,0) AS stored, COALESCE(o.usable,0) AS usable,
       COALESCE(o.matched_indicator,0) AS matched_indicator,
       CASE WHEN t.defaults = 1 THEN COALESCE(o.matched_score,0) END AS matched_score,
       t.defaults AS default_templates
FROM calendar c CROSS JOIN template t
LEFT JOIN observations o ON c.day = o.trade_date
ORDER BY c.day DESC
