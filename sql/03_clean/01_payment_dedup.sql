-- Payment multiplicity in the raw snapshot, separated into three categories.
--
--   repeated identifier : a payment_id that appears on more than one raw row (any cause)
--   exact duplicate     : an extra row whose every column is identical to another row with the same payment_id
--   conflicting version : a distinct row content sharing a payment_id with another, different content
--
-- One payment_id can carry both faults, so it is reported once with both counts.
-- Columns are read as text so that formatting differences (for example 100.0 and 100.00) count as
-- different content instead of being normalised away by type inference.
--
-- Resolution policy (documented, not applied silently by this query):
--   * exact duplicates are safe to collapse: keeping one copy loses no information;
--   * conflicting versions are NOT resolved here. Every version stays visible in this result; the
--     golden payment base keeps the source-of-record version and the generator writes the other
--     versions to quarantine/payments_conflicting_ids.csv for review. No version is discarded unreviewed.
-- Never use payment_reference as a deduplication key.
WITH raw AS (
    SELECT payment_id,
           md5(concat_ws(chr(31),
               coalesce(payment_id, '<null>'), coalesce(account_id, '<null>'), coalesce(borrower_id, '<null>'),
               coalesce(event_at, '<null>'), coalesce(amount, '<null>'), coalesce(payment_status, '<null>'),
               coalesce(payment_method, '<null>'), coalesce(provider_id, '<null>'),
               coalesce(payment_reference, '<null>'))) AS row_hash
    FROM read_csv('raw_snapshot/payments.csv', all_varchar = true, header = true)
), per_id AS (
    SELECT payment_id,
           COUNT(*) AS raw_rows,
           COUNT(DISTINCT row_hash) AS distinct_versions
    FROM raw
    GROUP BY payment_id
    HAVING COUNT(*) > 1
)
SELECT payment_id,
       raw_rows,
       distinct_versions,
       raw_rows - distinct_versions AS exact_duplicate_excess_rows,
       distinct_versions - 1 AS conflicting_version_excess_rows,
       CASE WHEN distinct_versions = 1 THEN 'EXACT_DUPLICATE'
            WHEN raw_rows = distinct_versions THEN 'CONFLICTING_VERSIONS'
            ELSE 'EXACT_DUPLICATE_AND_CONFLICTING_VERSIONS' END AS multiplicity_type,
       CASE WHEN distinct_versions = 1 THEN 'COLLAPSE_TO_ONE_ROW'
            ELSE 'QUARANTINE_FOR_REVIEW' END AS resolution
FROM per_id
ORDER BY multiplicity_type, payment_id;
