-- Gross (non-attributed) recovery rate, January to July.
-- Numerator: SUCCESS payments in the month. Denominator: outstanding_amount of accounts with dpd > 0, a
-- static snapshot value, so the rate is not a measured balance reduction.
-- Uses feature/recovery_payment_base_v1, the explicit versioned analytical convention.
WITH monthly AS (
    SELECT
        date_trunc('month', CAST(event_at AS TIMESTAMP)) AS month_start,
        SUM(CASE WHEN payment_status = 'SUCCESS' THEN CAST(amount AS DOUBLE) ELSE 0 END) AS success_recovery
    FROM read_csv_auto('feature/recovery_payment_base_v1.csv')
    GROUP BY 1
), eligible AS (
    SELECT SUM(CASE WHEN dpd > 0 THEN CAST(outstanding_amount AS DOUBLE) ELSE 0 END) AS eligible_outstanding
    FROM read_csv_auto('golden/dim_accounts.csv')
)
SELECT
    m.month_start,
    m.success_recovery,
    e.eligible_outstanding,
    m.success_recovery / NULLIF(e.eligible_outstanding,0) AS recovery_rate
FROM monthly m
CROSS JOIN eligible e
WHERE m.month_start BETWEEN DATE '2026-01-01' AND DATE '2026-07-01'
ORDER BY m.month_start;
