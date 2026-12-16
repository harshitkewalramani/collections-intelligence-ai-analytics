-- Relative change in SUCCESS recovery from February to March 2026 (calendar months of different length).
WITH monthly AS (
    SELECT
        date_trunc('month', CAST(event_at AS TIMESTAMP)) AS month_start,
        SUM(CASE WHEN payment_status='SUCCESS' THEN CAST(amount AS DOUBLE) ELSE 0 END) AS success_recovery
    FROM read_csv_auto('feature/recovery_payment_base_v1.csv')
    GROUP BY 1
)
SELECT
    ((MAX(CASE WHEN month_start=DATE '2026-03-01' THEN success_recovery END) /
      MAX(CASE WHEN month_start=DATE '2026-02-01' THEN success_recovery END)) - 1) AS feb_mar_mom
FROM monthly;
