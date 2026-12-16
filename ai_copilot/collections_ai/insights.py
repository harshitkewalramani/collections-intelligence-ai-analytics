"""Deterministic observations with executable evidence and explicit decision limits."""
from __future__ import annotations

from typing import Any

import duckdb

from . import analysis, semantic, sqlsafe
from .semantic import Period


def generate(con: duckdb.DuckDBPyConnection, a: Period, b: Period) -> list[dict[str, Any]]:
    rc = analysis.root_cause(con, a, b)
    observations = []
    for metric_id in ("gross_recovery", "targeted_accounts", "calls_made", "contact_rate",
                      "payment_conversion", "cohort_recovery_per_targeted_account"):
        value = rc["values"][metric_id]
        observations.append({"kind": "KPI change", "title": semantic.registry().get(metric_id)["name"],
                             "period_a": a.label, "period_b": b.label, "evidence": value,
                             "magnitude": value["pct_change"], "magnitude_unit": "relative change",
                             "limitations": "Observed change across different populations and calendar windows. No causal effect is identified.",
                             "next_action": "Review denominators, exposure and segment contributions before operational decisions.",
                             "human_review_required": True})
    observations.append({"kind": "Metric interpretation", "title": "Reach and efficiency use different denominators",
                         "period_a": a.label, "period_b": b.label,
                         "evidence": {m: rc["values"][m] for m in ("targeted_accounts", "gross_recovery_per_day", "cohort_recovery_per_targeted_account")},
                         "magnitude": None, "magnitude_unit": None,
                         "limitations": "Targeted cohorts differ. Same-month payment overlap does not establish payment after targeting.",
                         "next_action": "Compare calendar-normalized totals and targeted-cohort yield together. Validate a randomized pilot.",
                         "human_review_required": True})
    channel = semantic.registry().calculate(con, "payment_conversion", b, "campaign_channel")
    observations.append({"kind": "Campaign comparison", "title": "Observed conversion by campaign channel",
                         "period_a": None, "period_b": b.label, "evidence": channel.records(),
                         "magnitude": None, "magnitude_unit": None,
                         "limitations": "Channel populations can overlap and differ in selection and exposure. Campaign links are unreliable.",
                         "next_action": "Use the observed differences to stratify a proposed randomized pilot. Obtain cost and guardrail data.",
                         "human_review_required": True})
    quality = sqlsafe.execute(con, "SELECT COUNT(*) AS records, COUNT(*) FILTER (WHERE maturity_anomaly) AS flags FROM promises").records()[0]
    observations.append({"kind": "Operational data quality", "title": "Promise maturity flags need validation",
                         "period_a": None, "period_b": "full release snapshot", "evidence": quality,
                         "magnitude": quality["flags"], "magnitude_unit": "flagged records",
                         "limitations": "Uses the shipped flag. Status-update chronology requires source validation.",
                         "next_action": "Reconcile status timestamps before using promise outcomes for operational assessment.",
                         "human_review_required": True})
    observations.append({"kind": "Missing information", "title": "Rollout economics and causal evidence are unavailable",
                         "period_a": a.label, "period_b": b.label,
                         "evidence": {"causal_conclusion": rc["causal_conclusion"], "source_tables": list(semantic.registry().get("gross_recovery")["sources"])},
                         "magnitude": None, "magnitude_unit": None,
                         "limitations": "No cost series, randomized control or strategy-change intervention is supplied.",
                         "next_action": "Collect costs and preregister treatment, outcome window, guardrails and rollout criteria.",
                         "human_review_required": True})
    return observations


def markdown(observations: list[dict[str, Any]]) -> str:
    lines = ["## Calculated observations", ""]
    for item in observations:
        lines += [f"### {item['title']}", "", f"Period {item['period_a'] or ''} to {item['period_b']}",
                  f"Evidence `{item['evidence']}`", "", item["limitations"], "", item["next_action"], ""]
    return "\n".join(lines)
