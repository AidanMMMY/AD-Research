-- PostgreSQL. Compare the *current schema* with revision e8f0a2c4d6e8.
-- Catalogs only. A matching btree prefix is a candidate, not proof of plan use:
-- inspect ordering, opclass, collation and EXPLAIN separately before changing DDL.
WITH expected(tbl, idx, cols) AS (
    VALUES
      ('research_note','ix_research_note_instrument_created',ARRAY['instrument_code','created_at']),
      ('sentiment_data','ix_sentiment_data_instrument_ingested',ARRAY['instrument_code','ingested_at']),
      ('sentiment_data','ix_sentiment_data_published_at',ARRAY['published_at']),
      ('ai_chat_session','ix_ai_chat_session_user_id',ARRAY['user_id']),
      ('ai_chat_message','ix_ai_chat_message_session_created',ARRAY['session_id','created_at']),
      ('signal','ix_signal_created_at_desc',ARRAY['created_at']),
      ('signal','ix_signal_etf_code_trade_date',ARRAY['etf_code','trade_date']),
      ('etf_score','idx_etf_score_template_date_rank',ARRAY['template_id','trade_date','rank_overall']),
      ('notification_log','ix_notification_log_config_created',ARRAY['config_id','created_at'])
), available AS (
    SELECT i.indrelid, ic.relname AS idx,
           i.indisvalid AND i.indisready AND i.indpred IS NULL AND am.amname = 'btree' AS usable,
           ARRAY(
               SELECT a.attname::text
               FROM unnest(i.indkey) WITH ORDINALITY AS k(num, pos)
               LEFT JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.num
               WHERE k.pos <= i.indnkeyatts
               ORDER BY k.pos
           ) AS cols
    FROM pg_index i
    JOIN pg_class ic ON ic.oid = i.indexrelid
    JOIN pg_am am ON am.oid = ic.relam
)
SELECT e.tbl, e.idx, c.reltuples::bigint AS estimated_rows,
       CASE WHEN c.oid IS NULL THEN 'table_absent'
            WHEN bool_or(a.ready AND a.idx = e.idx) THEN 'named_prefix'
            WHEN bool_or(a.ready) THEN 'alternative_prefix'
            WHEN bool_or(a.idx = e.idx) THEN 'check_definition'
            ELSE 'missing_prefix'
       END AS status,
       string_agg(a.idx, ', ' ORDER BY a.idx) FILTER (WHERE a.ready) AS candidates
FROM expected e
LEFT JOIN pg_class c ON c.relname = e.tbl AND c.relnamespace = current_schema()::regnamespace
LEFT JOIN LATERAL (
    SELECT a.idx, a.usable AND a.cols[1:cardinality(e.cols)] = e.cols AS ready
    FROM available a WHERE a.indrelid = c.oid
) a ON true
GROUP BY e.tbl, e.idx, c.oid, c.reltuples
ORDER BY estimated_rows DESC NULLS LAST, e.idx
