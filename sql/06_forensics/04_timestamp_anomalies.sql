-- Unsupported: event_at alone cannot establish recording latency or timestamp inversion.
SELECT 'unsupported' AS analysis_status,
       'Synthetic schema contains no status-history recorded_at timestamps; recorded-before-event anomalies cannot be measured.' AS limitation;
