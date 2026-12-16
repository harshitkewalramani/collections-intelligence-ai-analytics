-- Payment references shared by more than one account in the payment base. payment_reference is excluded
-- from the application database (data.SENSITIVE_COLUMNS), so this check reads the CSV directly.
SELECT payment_reference, COUNT(*) AS rows, COUNT(DISTINCT account_id) AS accounts,
       COUNT(DISTINCT amount) AS amounts
FROM read_csv_auto('feature/recovery_payment_base_v1.csv')
WHERE payment_reference IS NOT NULL AND payment_reference <> ''
GROUP BY 1 HAVING COUNT(DISTINCT account_id) > 1 ORDER BY rows DESC, payment_reference;
