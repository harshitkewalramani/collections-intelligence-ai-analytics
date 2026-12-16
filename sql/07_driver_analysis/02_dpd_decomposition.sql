-- February to March change in SUCCESS recovery, split by account DPD bucket.
--
-- Buckets follow the governed definition: 1-30, 31-60, 61-90, 91-120, 120+, and dpd<=0 (not past due).
-- The dpd<=0 bucket is kept so that bucket changes add up exactly to the total change.
-- DPD is the static value in golden/dim_accounts.csv, not the DPD at payment time.
--
-- Two shares are reported, both calculated, never fixed:
--   share_of_net_change   = bucket change / total net change. Signed. When buckets move in opposite
--                           directions and the net change is small, these shares can be negative or far
--                           above 100% (for example -334%). That is arithmetic, not a finding: it means the
--                           buckets offset each other, and the net change is a poor denominator.
--   share_of_gross_movement = |bucket change| / sum of |bucket changes|. Always between 0 and 1 and adds to 1;
--                           use it to say which buckets moved most, regardless of direction.
-- direction_vs_net flags buckets that moved against the total (OFFSETTING).
-- This decomposition describes where the change happened; it does not explain why, and it is not causal.
WITH pay AS (
    SELECT date_trunc('month', CAST(event_at AS TIMESTAMP)) AS month_start, account_id,
           SUM(CASE WHEN payment_status = 'SUCCESS' THEN CAST(amount AS DECIMAL(18, 2)) ELSE 0 END) AS recovery
    FROM read_csv_auto('feature/recovery_payment_base_v1.csv')
    GROUP BY 1, 2
), acct AS (
    SELECT account_id, dpd FROM read_csv_auto('golden/dim_accounts.csv')
), bucketed AS (
    SELECT CASE WHEN dpd BETWEEN 1 AND 30 THEN '1-30'
                WHEN dpd BETWEEN 31 AND 60 THEN '31-60'
                WHEN dpd BETWEEN 61 AND 90 THEN '61-90'
                WHEN dpd BETWEEN 91 AND 120 THEN '91-120'
                WHEN dpd > 120 THEN '120+'
                ELSE 'dpd<=0' END AS dpd_bucket,
           SUM(CASE WHEN month_start = DATE '2026-02-01' THEN recovery ELSE 0 END) AS feb_recovery,
           SUM(CASE WHEN month_start = DATE '2026-03-01' THEN recovery ELSE 0 END) AS mar_recovery
    FROM pay JOIN acct USING (account_id)
    WHERE month_start IN (DATE '2026-02-01', DATE '2026-03-01')
    GROUP BY 1
), changes AS (
    SELECT *, mar_recovery - feb_recovery AS change FROM bucketed
), totals AS (
    SELECT SUM(change) AS net_change, SUM(abs(change)) AS gross_movement FROM changes
)
SELECT c.dpd_bucket, c.feb_recovery, c.mar_recovery, c.change,
       t.net_change, t.gross_movement,
       CAST(c.change AS DOUBLE) / NULLIF(CAST(t.net_change AS DOUBLE), 0) AS share_of_net_change,
       CAST(abs(c.change) AS DOUBLE) / NULLIF(CAST(t.gross_movement AS DOUBLE), 0) AS share_of_gross_movement,
       CASE WHEN t.net_change = 0 OR c.change = 0 THEN 'NEUTRAL'
            WHEN sign(c.change) = sign(t.net_change) THEN 'SAME_DIRECTION'
            ELSE 'OFFSETTING' END AS direction_vs_net
FROM changes c CROSS JOIN totals t
ORDER BY CASE c.dpd_bucket WHEN 'dpd<=0' THEN 0 WHEN '1-30' THEN 1 WHEN '31-60' THEN 2
                            WHEN '61-90' THEN 3 WHEN '91-120' THEN 4 ELSE 5 END;
