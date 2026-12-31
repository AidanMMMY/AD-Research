-- Retired after the adjustment-basis incident. Do not infer corporate actions
-- from a price ratio or reset every ETF. See scripts/audit_adjustment_seams.sql.
DO $$
BEGIN
    RAISE EXCEPTION 'Synthetic factor writes retired. Verify dated source evidence.';
END $$;
