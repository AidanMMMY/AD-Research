-- Read-only diagnostic. Avoid cross-joining templates, and never count a
-- historical score on the same day as evidence of a causal miscalculation.
WITH bars AS (
    SELECT b.etf_code, b.trade_date, b.close, b.low, b.high, b.open
    FROM instrument_daily_bar b
    JOIN etf_info f ON f.code = b.etf_code
    WHERE f.market = 'CRYPTO' AND f.status = 'active' AND NOT b.is_synthetic
      AND LEAST(b.open, b.high, b.low, b.close) <= 0
)
SELECT b.etf_code,
       COUNT(*) AS nonpositive_bars,
       COUNT(*) FILTER (WHERE b.close = 0) AS zero_close,
       COUNT(*) FILTER (
           WHERE b.open = 0 AND b.high = 0 AND b.low = 0 AND b.close = 0
       ) AS all_zero,
       COUNT(i.etf_code) AS indicator_days,
       COUNT(i.ma20) AS ma20_days,
       COUNT(*) FILTER (WHERE i.ma20 = 0) AS zero_ma20_days,
       COUNT(*) FILTER (
           WHERE EXISTS (
               SELECT 1 FROM etf_score s
               WHERE s.etf_code = b.etf_code AND s.trade_date = b.trade_date
                 AND s.composite_score IS NOT NULL
           )
       ) AS days_with_score
FROM bars b
LEFT JOIN etf_indicator i
    ON (i.etf_code, i.trade_date) = (b.etf_code, b.trade_date)
GROUP BY b.etf_code
ORDER BY b.etf_code
