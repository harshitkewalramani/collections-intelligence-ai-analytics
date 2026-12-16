# Methodology

## Recovery definitions
Gross recovery sums SUCCESS payment amounts within inclusive start/exclusive end windows. Campaign-attributed recovery uses distinct payment IDs under a 30-day targeting rule. Targeting preceding payment does not establish causation.

## Root cause approach
Compare gross amounts, calendar-day rates, targeting reach and cohort yield separately. Unequal windows, cohort selection and absent costs prevent causal or profitable rollout conclusions. Use a randomized pilot before a large rollout. Sample size is a planning approximation.

## Evidence
Metric definitions live in metrics.yaml. SQL is read-only and validated. Documents supply context, not calculated financial values.

## Campaign-window matching
Targeting is date-grain. A row matches when campaign start DATE <= target_date <= campaign end DATE, inclusive. Time-of-day on campaign timestamps is intentionally discarded. The measure covers the full snapshot, not the selected KPI month. Denominator: rows with a known campaign, target date and valid non-null start/end dates. Missing or invalid windows are reported as unknown and excluded from the comparable denominator. This measure checks date consistency and establishes no causal campaign effect. App, root-cause caveats and exported reports use collections_ai.quality.

## Unsupported source analyses
The package does not contain disposition history/anomaly flags or status-history recorded_at timestamps. The corresponding two SQL templates return explicit unsupported diagnostics. Call status is not disposition evidence; event_at alone cannot establish recording latency.
