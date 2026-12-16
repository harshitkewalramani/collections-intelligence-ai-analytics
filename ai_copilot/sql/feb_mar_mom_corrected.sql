-- Feb to Mar month-over-month change in successful payment amount, computed on the synthetic analytical DB (payments table). Demonstration query only.

WITH monthly AS (

    SELECT date_trunc('month', event_at) AS month_start,

           SUM(CASE WHEN payment_status = 'SUCCESS' THEN amount ELSE 0 END) AS success_recovery

    FROM payments

    GROUP BY 1

)

SELECT MAX(CASE WHEN month_start = DATE '2026-03-01' THEN success_recovery END)

       / NULLIF(MAX(CASE WHEN month_start = DATE '2026-02-01' THEN success_recovery END), 0) - 1 AS feb_mar_mom

FROM monthly
