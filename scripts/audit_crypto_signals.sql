-- System signals only. Compare to the bar used for the decision, not the
-- signal's trade_date. A normal prior UTC close can also carry stale=true.
-- Read-only. Returns aggregate evidence, never parameters or user identifiers.
WITH invalid AS (
    SELECT b.etf_code, b.trade_date, b.close
    FROM instrument_daily_bar b JOIN etf_info i ON i.code = b.etf_code
    WHERE (i.market = 'CRYPTO' OR i.instrument_type = 'CRYPTO')
      AND (b.is_synthetic OR b.open IS NULL OR b.high IS NULL
           OR b.low IS NULL OR b.close IS NULL OR b.low <= 0
           OR b.low > LEAST(b.open, b.close) OR b.high < GREATEST(b.open, b.close))
)
SELECT s.etf_code, s.signal_type,
       COUNT(*) AS invalid_anchor_signals,
       COUNT(*) FILTER (WHERE b.close = 0) AS zero_close,
       MIN(s.trade_date) AS first_signal, MAX(s.trade_date) AS last_signal,
       MIN(b.trade_date) AS first_evidence, MAX(b.trade_date) AS last_evidence,
       COUNT(*) FILTER (WHERE s.extra_data->>'stale' = 'true') AS flagged_stale
FROM signal s JOIN invalid b ON b.etf_code = s.etf_code
    AND s.extra_data->>'as_of_date' = to_char(b.trade_date, 'YYYY-MM-DD')
WHERE s.user_id IS NULL
GROUP BY s.etf_code, s.signal_type
ORDER BY invalid_anchor_signals DESC, s.etf_code, s.signal_type
