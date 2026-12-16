"""Design of the proposed (not executed) randomized pilot."""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import Any

import duckdb

from .semantic import Period


def sample_size_per_arm(std: float, minimum_effect: float, alpha: float = 0.05, power: float = 0.8) -> int:
    """Two-sided, two-sample comparison of means with equal arms and variance."""
    if std <= 0 or minimum_effect <= 0:
        raise ValueError("std and minimum_effect must be positive")
    if not all(math.isfinite(v) for v in (std, minimum_effect, alpha, power)):
        raise ValueError("Sizing inputs must be finite")
    if not 0 < alpha < 1 or not 0.5 < power < 1:
        raise ValueError("alpha must be between 0 and 1 and power between 0.5 and 1")
    z = NormalDist().inv_cdf(1 - alpha / 2) + NormalDist().inv_cdf(power)
    return math.ceil(2 * (z * std / minimum_effect) ** 2)


def baseline(con: duckdb.DuckDBPyConnection, period: Period) -> dict[str, float]:
    """Calendar-period recovery per targeted account, including zeros.

    March supplies 31 calendar days. Transfer to a proposed 30-day trial requires validation.
    """
    row = con.execute(
        """WITH cohort AS (SELECT DISTINCT account_id FROM targeting WHERE target_date >= $start AND target_date < $end),
        paid AS (SELECT account_id, SUM(amount) AS amount FROM payments
                 WHERE payment_status = 'SUCCESS' AND event_at >= $start AND event_at < $end GROUP BY 1)
        SELECT COUNT(*), AVG(CAST(COALESCE(amount, 0) AS DOUBLE)), STDDEV_SAMP(CAST(COALESCE(amount, 0) AS DOUBLE))
        FROM cohort LEFT JOIN paid USING (account_id)""",
        {"start": period.start, "end": period.end},
    ).fetchone()
    return {"accounts": row[0], "mean": row[1], "std": row[2]}


def _sizing_note(relative_mde: float, per_arm: int, eligible: int) -> str:
    note = f"Detecting a {relative_mde:.0%} lift needs about {per_arm:,} accounts per arm; {eligible:,} accounts are eligible."
    if 2 * per_arm <= eligible:
        return note
    best = relative_mde * math.sqrt(per_arm / (eligible // 2))
    return (f"{note} That is not enough for one 30-day wave: enrolling all of them detects about a {best:.1%} lift. "
            "Accept the larger minimum effect or validate variance reduction with pre-period covariates. "
            "Repeated waves require fresh independent accounts or a repeated-measures design with carryover controls.")


def pilot_design(con: duckdb.DuckDBPyConnection, relative_mde: float = 0.10,
                 alpha: float = 0.05, power: float = 0.8) -> dict[str, Any]:
    stats = baseline(con, Period.month(2026, 3))
    effect = stats["mean"] * relative_mde
    n = sample_size_per_arm(stats["std"], effect, alpha, power)
    eligible = con.execute("SELECT COUNT(*) FROM accounts WHERE dpd > 0").fetchone()[0]
    per_arm_available = eligible // 2
    return {
        "status": "PROPOSED - not executed",
        "arms": 2,
        "objective": "Decide whether the new collections strategy raises recovery enough to justify wider rollout.",
        "hypothesis": "Accounts under the new strategy recover more per account in 30 days than accounts under current practice.",
        "design": "Randomize eligible accounts (dpd > 0) 50/50, stratified by risk_segment, loan_type and DPD bucket.",
        "control": "Current targeting and contact practice.",
        "treatment": "The proposed strategy, defined and versioned before launch.",
        "primary_metric": "Successful recovery per assigned account over 30 days (intention to treat).",
        "guardrails": ["Complaint rate", "Contact attempts per account", "Payment reversal rate", "Calls outside permitted hours"],
        "baseline": stats,
        "relative_mde": relative_mde,
        "absolute_mde": effect,
        "alpha": alpha,
        "power": power,
        "sample_per_arm": n,
        "sample_total": 2 * n,
        "eligible_accounts": eligible,
        "feasible_with_eligible_accounts": 2 * n <= eligible,
        # Smallest relative lift detectable if every eligible account is enrolled for one 30-day wave.
        "detectable_relative_mde": relative_mde * math.sqrt(n / per_arm_available),
        "sizing_note": _sizing_note(relative_mde, n, eligible),
        "evaluation": "Difference in means with 95% confidence interval; pre-registered segments only; check sample ratio mismatch.",
        "rollout_criteria": "Lower bound of the interval above the break-even effect (needs cost data) and no guardrail deterioration.",
        "risks": ["March is a 31-day calendar baseline, not a validated 30-day post-assignment outcome window",
                  "Repeated accounts across waves are dependent observations and cannot be counted as new independent units",
                  "Carryover, spillover and clustering require a revised power analysis before launch",
                  "Skewed amounts inflate variance", "Contamination if agents work both arms",
                  "No cost data, so break-even cannot yet be set", "Identifiers must be fixed to stop one borrower landing in both arms"],
        "human_review_required": True,
    }
