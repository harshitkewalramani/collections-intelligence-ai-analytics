-- Static key-handling guidance for the synthetic golden layer. This query returns fixed text; it does not
-- test the data. The synthetic schema has no source_system or source_record_id columns, so record-level
-- lineage is limited to each table's own identifier (payment_id, call_id, target_id, visit_id, ptp_id).
SELECT 'account_id' AS key_name, 'analytical spine; foreign keys checked in tests' AS treatment
UNION ALL SELECT 'borrower_id', 'recorded value with injected mismatches and blanks; not used for identity-level joins'
UNION ALL SELECT 'agent_id', 'recorded value; not treated as a verified person'
UNION ALL SELECT 'payment_id / call_id', 'record identifier; repeated in raw snapshots, see sql/03_clean/01_payment_dedup.sql';
