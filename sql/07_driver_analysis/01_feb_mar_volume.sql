-- February and March volumes: targeted accounts, calls, contacted accounts and paying accounts.
WITH t AS (
  SELECT date_trunc('month', CAST(target_date AS DATE)) month_start, COUNT(DISTINCT account_id) targeted_accounts
  FROM read_csv_auto('golden/golden_targeting.csv') GROUP BY 1
),
c AS (
  SELECT date_trunc('month', CAST(event_at AS TIMESTAMP)) month_start,
         COUNT(*) calls_made,
         COUNT(DISTINCT CASE WHEN call_status='ANSWERED' THEN account_id END) accounts_contacted
  FROM read_csv_auto('golden/golden_calls.csv') GROUP BY 1
),
p AS (
  SELECT date_trunc('month', CAST(event_at AS TIMESTAMP)) month_start,
         COUNT(DISTINCT CASE WHEN payment_status='SUCCESS' THEN account_id END) accounts_paying
  FROM read_csv_auto('feature/recovery_payment_base_v1.csv') GROUP BY 1
)
SELECT t.month_start, targeted_accounts, calls_made, accounts_contacted, accounts_paying
FROM t JOIN c USING(month_start) JOIN p USING(month_start)
WHERE t.month_start IN (DATE '2026-02-01', DATE '2026-03-01')
ORDER BY 1;
