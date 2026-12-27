-- PostgreSQL, read-only. Counts system-published candidates, not orders,
-- simulated accounts or network requests. These are per date, before
-- checking price anchors, balances, positions or prior execution.
-- Keep the legacy suffix route as a baseline for the quote provider audit.
WITH scoped AS (
    SELECT s.trade_date, s.etf_code, s.signal_type, s.strength,
           i.market, i.instrument_type, i.currency,
           CASE WHEN right(s.etf_code, 3) IN ('.SH', '.SZ', '.HK', '.BJ', '.JP', '.US')
                THEN right(s.etf_code, 3) ELSE 'other' END AS suffix,
           CASE WHEN right(s.etf_code, 3) IN ('.SH', '.SZ') THEN 'cn_etf'
                WHEN right(s.etf_code, 3) = '.US' THEN 'us'
                WHEN right(s.etf_code, 3) = '.HK' THEN 'hk_unavailable'
                ELSE 'crypto' END AS legacy_route
    FROM signal s
    LEFT JOIN etf_info i ON i.code = s.etf_code
    WHERE s.user_id IS NULL
      AND s.signal_type IN ('BUY', 'SELL')
      AND s.trade_date = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Shanghai')::date
)
SELECT trade_date, legacy_route, market, instrument_type, currency, suffix,
       COUNT(*) AS candidates, COUNT(DISTINCT etf_code) AS symbols,
       COUNT(*) FILTER (WHERE signal_type = 'SELL') AS sells,
       COUNT(*) FILTER (WHERE signal_type = 'BUY') AS buys,
       COUNT(*) FILTER (WHERE signal_type = 'BUY' AND strength = 0) AS zero_strength_buys,
       COUNT(*) FILTER (WHERE signal_type = 'BUY' AND strength IS NULL) AS missing_strength_buys,
       COUNT(*) FILTER (WHERE signal_type = 'BUY'
           AND (strength IS NULL OR abs(strength::bigint) >= 10)) AS buys_after_sizing
FROM scoped
GROUP BY trade_date, legacy_route, market, instrument_type, currency, suffix
ORDER BY candidates DESC, legacy_route, market, instrument_type, currency, suffix;
