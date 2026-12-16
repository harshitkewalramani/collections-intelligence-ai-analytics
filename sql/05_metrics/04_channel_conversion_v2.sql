-- Channel touch-to-payment rate: share of touched accounts that paid within 7 days of a touch.
--
-- Population (denominator): distinct accounts with at least one eligible touch on the channel.
--   Touch events, as in the v2 touch definition: every recorded call (CALL), digital events with
--   event_type DELIVERED, READ or CLICKED (channel SMS or WHATSAPP), and every field visit (FIELD).
--   Only touches up to 7 days before the snapshot end (2026-08-09, exclusive) are eligible, so every
--   touch has a complete 7-day outcome window.
-- Outcome (numerator): accounts in the denominator with a SUCCESS payment at or after a touch on that
--   channel and no more than 7 days later (inclusive). FAILED, PENDING and REVERSED payments do not count.
-- Accounts without any payment stay in the denominator and are never in the numerator.
-- Channel assignment: by the channel of the touch event itself.
-- Accounts touched on several channels count in every channel that touched them, so rates and
--   counts are not additive across channels; multi_channel_accounts shows how many overlap.
--
-- This is an observed association, not a causal effect: accounts are not randomly assigned to
-- channels, and payments may have happened without the touch. Do not read the ranking as a channel winner.
-- The earlier version of this template read attribution/attribution_results.csv, which contains only
-- payment rows, so every touched account in it had paid and every rate was 100%.
WITH params AS (
    SELECT TIMESTAMP '2026-08-09 00:00:00' AS snapshot_end, INTERVAL 7 DAY AS window_length
), touches AS (
    SELECT account_id, 'CALL' AS channel, CAST(event_at AS TIMESTAMP) AS touch_at
    FROM read_csv_auto('golden/golden_calls.csv')
    UNION ALL
    SELECT account_id, channel, CAST(event_at AS TIMESTAMP)
    FROM read_csv_auto('golden/golden_digital_events.csv')
    WHERE event_type IN ('DELIVERED', 'READ', 'CLICKED')
    UNION ALL
    SELECT account_id, 'FIELD', CAST(event_at AS TIMESTAMP)
    FROM read_csv_auto('golden/golden_field_visits.csv')
), eligible AS (
    SELECT t.* FROM touches t, params
    WHERE t.touch_at <= params.snapshot_end - params.window_length
), success AS (
    SELECT account_id, CAST(event_at AS TIMESTAMP) AS paid_at
    FROM read_csv_auto('feature/recovery_payment_base_v1.csv')
    WHERE payment_status = 'SUCCESS'
), converted AS (
    SELECT DISTINCT e.channel, e.account_id
    FROM eligible e
    JOIN success s ON s.account_id = e.account_id
    CROSS JOIN params
    WHERE s.paid_at >= e.touch_at AND s.paid_at <= e.touch_at + params.window_length
), channels_per_account AS (
    SELECT account_id, COUNT(DISTINCT channel) AS channels FROM eligible GROUP BY account_id
)
SELECT e.channel,
       COUNT(DISTINCT e.account_id) AS touched_accounts,
       COUNT(DISTINCT c.account_id) AS converted_accounts,
       COUNT(DISTINCT e.account_id) - COUNT(DISTINCT c.account_id) AS touched_without_payment,
       COUNT(DISTINCT CASE WHEN m.channels > 1 THEN e.account_id END) AS multi_channel_accounts,
       COUNT(DISTINCT c.account_id) * 1.0 / NULLIF(COUNT(DISTINCT e.account_id), 0) AS conversion_rate
FROM eligible e
LEFT JOIN converted c ON c.channel = e.channel AND c.account_id = e.account_id
JOIN channels_per_account m ON m.account_id = e.account_id
GROUP BY e.channel
ORDER BY e.channel;
