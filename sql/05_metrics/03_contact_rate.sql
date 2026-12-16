-- Monthly contact rate: ANSWERED calls divided by all recorded calls.
SELECT
  date_trunc('month', CAST(event_at AS TIMESTAMP)) AS month_start,
  SUM(CASE WHEN call_status='ANSWERED' THEN 1 ELSE 0 END) * 1.0 / COUNT(*) AS contact_rate,
  COUNT(*) AS calls
FROM read_csv_auto('golden/golden_calls.csv')
GROUP BY 1
ORDER BY 1;
