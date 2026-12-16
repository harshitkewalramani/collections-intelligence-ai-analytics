-- Staging pattern for raw payments: type casting with explicit cast-failure flags.
-- This file shows the staging rules; the application database is built by ai_copilot/collections_ai/data.py
-- from the golden and feature files, not from this query.
-- IDs stay VARCHAR. event_at is parsed to TIMESTAMP and amount to DECIMAL(18,2) with TRY_CAST.
-- A value that is present but cannot be cast becomes NULL and is flagged in a *_cast_failed column;
-- no row is dropped. Duplicates and conflicting versions are handled in sql/03_clean, not here.
WITH raw AS (
    SELECT * FROM read_csv('raw_snapshot/payments.csv', all_varchar = true, header = true)
)
SELECT
    payment_id,
    account_id,
    TRY_CAST(event_at AS TIMESTAMP) AS event_at,
    TRY_CAST(amount AS DECIMAL(18, 2)) AS amount,
    payment_status,
    payment_method,
    (event_at IS NOT NULL AND event_at <> '' AND TRY_CAST(event_at AS TIMESTAMP) IS NULL) AS event_at_cast_failed,
    (amount IS NOT NULL AND amount <> '' AND TRY_CAST(amount AS DECIMAL(18, 2)) IS NULL) AS amount_cast_failed
FROM raw;
