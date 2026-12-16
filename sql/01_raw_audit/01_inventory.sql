-- Inventory the four raw snapshots actually supplied by the synthetic generator.
SELECT 'borrowers' AS table_name, COUNT(*) AS rows FROM read_csv_auto('raw_snapshot/borrowers.csv')
UNION ALL
SELECT 'agents' AS table_name, COUNT(*) AS rows FROM read_csv_auto('raw_snapshot/agents.csv')
UNION ALL
SELECT 'calls' AS table_name, COUNT(*) AS rows FROM read_csv_auto('raw_snapshot/calls.csv')
UNION ALL
SELECT 'payments' AS table_name, COUNT(*) AS rows FROM read_csv_auto('raw_snapshot/payments.csv')
ORDER BY table_name;
