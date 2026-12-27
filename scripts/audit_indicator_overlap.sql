-- Read-only, 14-day window by downstream start, Shanghai wall time.
-- Includes only completed intervals. Overlap does not imply changed inputs
-- or incorrect scores. Do not infer trade dates from these wall times.
WITH runs AS (
    SELECT id, job_name, status, start_time, end_time, records_count
    FROM etl_log
    WHERE job_name IN ('indicator_calculation', 'score_calculation', 'signal_generation')
      AND start_time < CURRENT_TIMESTAMP
      AND end_time > CURRENT_TIMESTAMP - INTERVAL '14 days'
      AND end_time > start_time
), downstream AS (
    SELECT * FROM runs
    WHERE job_name IN ('score_calculation', 'signal_generation')
      AND start_time >= CURRENT_TIMESTAMP - INTERVAL '14 days'
), overlapping_runs AS (
    SELECT d.id,
           MIN(i.start_time) AS first_indicator_start,
           MAX(i.end_time) AS last_indicator_end
    FROM downstream d
    JOIN runs i ON i.job_name = 'indicator_calculation'
               AND i.start_time < d.end_time AND d.start_time < i.end_time
    GROUP BY d.id
)
SELECT d.job_name,
       d.start_time AT TIME ZONE 'Asia/Shanghai' AS started,
       d.end_time AT TIME ZONE 'Asia/Shanghai' AS finished,
       d.status, d.records_count,
       o.first_indicator_start AT TIME ZONE 'Asia/Shanghai' AS overlapping_start,
       o.last_indicator_end AT TIME ZONE 'Asia/Shanghai' AS overlapping_end
FROM downstream d
LEFT JOIN overlapping_runs o ON d.id = o.id
ORDER BY d.start_time DESC
