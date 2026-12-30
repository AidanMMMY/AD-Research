-- Read-only aggregate triage. The instrument/account metadata is current.
-- No historic authorization, FX rate or execution path can be inferred here.
SELECT o.status,
       COUNT(*) AS orders,
       COUNT(o.filled_at) AS dated_fills,
       COUNT(*) FILTER (WHERE s.id IS NULL) AS no_linked_signal,
       COUNT(*) FILTER (WHERE s.id IS NOT NULL AND s.etf_code <> o.instrument_code) AS different_instrument,
       COUNT(*) FILTER (WHERE s.id IS NOT NULL AND s.signal_type <> o.order_type) AS different_direction,
       COUNT(*) FILTER (WHERE s.id IS NOT NULL AND s.created_at > o.created_at) AS signal_created_later,
       COUNT(*) FILTER (WHERE a.scheduled_since IS NULL) AS no_current_schedule,
       COUNT(*) FILTER (WHERE a.scheduled_since > o.created_at) AS before_current_schedule,
       COUNT(*) FILTER (WHERE NULLIF(trim(e.currency),'') IS NULL
                         OR NULLIF(trim(a.currency),'') IS NULL) AS unknown_currency,
       COUNT(*) FILTER (WHERE NULLIF(trim(e.currency),'') <> NULLIF(trim(a.currency),'')) AS different_currency,
       COUNT(*) FILTER (WHERE NULLIF(trim(e.currency),'') = NULLIF(trim(a.currency),'')) AS same_currency
FROM paper_trade_order o
LEFT JOIN paper_trade_account a ON a.id=o.account_id
LEFT JOIN etf_info e ON e.code=o.instrument_code
LEFT JOIN signal s ON s.id=o.signal_id
GROUP BY o.status
ORDER BY o.status
