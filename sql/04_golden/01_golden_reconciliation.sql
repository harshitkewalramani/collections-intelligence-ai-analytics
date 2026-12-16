-- Derive accounting checks; these are not supplied source columns.
SELECT *, raw_rows - exact_duplicates_removed = clean_rows AS raw_to_clean_check,
          clean_rows - quarantined_rows = golden_active_rows AS clean_to_golden_check
FROM read_csv_auto('control/reconciliation_log.csv') ORDER BY source_table;
