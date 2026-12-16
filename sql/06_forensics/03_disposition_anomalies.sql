-- Unsupported: call status is not a substitute for disposition history/anomaly flags.
SELECT 'unsupported' AS analysis_status,
       'Synthetic schema contains no disposition records or disposition_anomaly_flag; disposition anomalies cannot be measured.' AS limitation;
