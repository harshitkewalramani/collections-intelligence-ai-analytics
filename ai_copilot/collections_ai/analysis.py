"""Deterministic root cause, funnel and insight calculations. No LLM involved."""
from __future__ import annotations

from typing import Any

import duckdb

from . import semantic, quality
from .semantic import Period, format_value

CAVEATS = [
    "Decompositions are arithmetic: they show where a change sits, not what caused it.",
    "No control group or strategy-change date exists, so no causal effect is established.",
    "borrower_id and agent_id are unreliable, so borrower and agent drivers are not analysed.",
]


def _pct(before: float, after: float) -> float | None:
    return None if not before else after / before - 1


def compare(con: duckdb.DuckDBPyConnection, metric_id: str, a: Period, b: Period) -> dict[str, Any]:
    reg = semantic.registry()
    results = [reg.calculate(con, metric_id, p) for p in (a, b)]
    raw = [r.records()[0]["value"] if r.rows else None for r in results]
    before, after = [None if value is None else float(value) for value in raw]
    return {"metric": metric_id, "unit": reg.get(metric_id)["unit"], "period_a": a.label, "period_b": b.label,
            "value_a": before, "value_b": after,
            "change": None if before is None or after is None else after - before,
            "pct_change": None if before is None or after is None else _pct(before, after),
            "days_a": a.days, "days_b": b.days,
            "per_calendar_day_pct_change": None if not before or after is None else (after / b.days) / (before / a.days) - 1,
            "executed_sql": [semantic.display_sql(r) for r in results]}


def segment_contributions(con: duckdb.DuckDBPyConnection, a: Period, b: Period, dimension: str) -> list[dict[str, Any]]:
    reg = semantic.registry()
    rows = [{r[dimension]: float(r["value"]) for r in
             reg.calculate(con, "gross_recovery", p, group_by=dimension).records()} for p in (a, b)]
    total = sum(rows[1].values()) - sum(rows[0].values())
    out = [{"segment": key, "value_a": rows[0].get(key, 0.0), "value_b": rows[1].get(key, 0.0),
            "change": rows[1].get(key, 0.0) - rows[0].get(key, 0.0)} for key in sorted(set(rows[0]) | set(rows[1]))]
    for row in out:
        row["share_of_total_change"] = row["change"] / total if total else None
    return sorted(out, key=lambda r: -abs(r["change"]))


def root_cause(con: duckdb.DuckDBPyConnection, a: Period, b: Period) -> dict[str, Any]:
    """Investigate the change in gross recovery from period a to period b."""
    metrics = ("gross_recovery", "attributed_recovery", "gross_recovery_per_day", "targeted_accounts",
               "calls_made", "contacted_accounts", "contact_rate", "paying_accounts", "recovery_per_payer",
               "payment_conversion", "gross_recovery_per_targeted_account", "cohort_recovery_per_targeted_account")
    values = {m: compare(con, m, a, b) for m in metrics}
    executed_sql = [sql for value in values.values() for sql in value.pop("executed_sql")]
    if values["gross_recovery"]["value_a"] is None or values["gross_recovery"]["value_b"] is None:
        raise ValueError("Both comparison periods must contain successful payment data")
    gross = values["gross_recovery"]
    v0, v1 = gross["value_a"] or 0.0, gross["value_b"] or 0.0
    delta = v1 - v0

    def two_factor(name: str, volume_metric: str, rate_label: str, volume_label: str) -> dict[str, Any]:
        n0, n1 = values[volume_metric]["value_a"], values[volume_metric]["value_b"]
        r0, r1 = v0 / n0, v1 / n1
        return {"name": name, "volume_effect": (n1 - n0) * r0, "rate_effect": n1 * (r1 - r0),
                "volume_label": volume_label, "rate_label": rate_label}

    per_day = values["gross_recovery_per_day"]
    decompositions = [
        {"name": "days x recovery per day", "volume_label": "calendar days", "rate_label": "recovery per day",
         "volume_effect": (b.days - a.days) * per_day["value_a"],
         "rate_effect": b.days * (per_day["value_b"] - per_day["value_a"])},
    ]
    if all(values[m]["value_a"] and values[m]["value_b"] for m in ("paying_accounts", "targeted_accounts")):
        decompositions.append(two_factor("payers x recovery per payer", "paying_accounts",
                                         "recovery per payer", "number of payers"))
        decompositions.append(two_factor("targeted accounts x recovery per targeted account", "targeted_accounts",
                                         "recovery per targeted account", "targeted accounts"))

    findings: list[dict[str, str]] = [{
        "type": "arithmetic",
        "text": f"Gross recovery went from {format_value(v0, 'INR')} ({a.label}) to {format_value(v1, 'INR')} "
                f"({b.label}), a change of {gross['pct_change']:+.2%}."}]
    calendar_share = decompositions[0]["volume_effect"] / delta if delta else 0.0
    if a.days != b.days:
        findings.append({"type": "arithmetic", "text":
            f"{b.label} has {b.days} days against {a.days}. Recovery per day changed {per_day['pct_change']:+.2%}; "
            f"the difference in days accounts for {calendar_share:.0%} of the change."})
    for metric_id, label in (("targeted_accounts", "Targeted accounts"), ("calls_made", "Calls"),
                             ("contact_rate", "Contact rate"), ("recovery_per_payer", "Recovery per payer")):
        item = values[metric_id]
        if item["pct_change"] is not None:
            findings.append({"type": "association", "text":
                f"{label} changed {item['pct_change']:+.2%}; per calendar day "
                f"{(item['value_b'] / b.days) / (item['value_a'] / a.days) - 1:+.2%}."
                if metric_id in ("calls_made",) else f"{label} changed {item['pct_change']:+.2%}."})
    attributed = values["attributed_recovery"]
    findings.append({"type": "arithmetic", "text":
        f"Attributed (30-day targeting) recovery changed {attributed['pct_change']:+.2%}, "
        f"a different definition from gross."})
    cohort, conversion = values["cohort_recovery_per_targeted_account"], values["payment_conversion"]
    if cohort["pct_change"] is not None:
        findings.append({"type": "association", "text":
            f"Within targeted accounts only, recovery per account changed {cohort['pct_change']:+.2%} and payment "
            f"conversion {conversion['pct_change']:+.2%}. These compare different account groups over windows of "
            f"{a.days} and {b.days} days, so they are not evidence that a strategy worked."})
    per_day_change = per_day["pct_change"] or 0.0
    calendar_driven = a.days != b.days and 0.8 < calendar_share <= 1.2 and abs(per_day_change) <= 0.02
    if calendar_driven:
        hypothesis = ("The calendar-day term accounts for most of the arithmetic change. Daily totals were nearly flat. "
                      "No causal effect is identified.")
    elif a.days != b.days and calendar_share > 1.2:
        hypothesis = (f"The extra calendar days account for more than the whole change: recovery per day moved the other way "
                      f"({per_day_change:+.2%}). No causal effect is identified.")
    else:
        hypothesis = "Part of the change may reflect operating differences; a randomized test is needed to attribute it."
    findings.append({"type": "hypothesis", "text": hypothesis})

    return {"period_a": a.label, "period_b": b.label, "values": values, "decompositions": decompositions,
            "executed_sql": executed_sql,
            "calendar_share_of_change": calendar_share,
            "calendar_days_relative_change": b.days / a.days - 1,
            "calendar_days_change": b.days - a.days,
            "segments": {d: segment_contributions(con, a, b, d) for d in ("dpd_bucket", "loan_type", "risk_segment")},
            "findings": findings, "causal_conclusion": "none established", "campaign_window": quality.campaign_window(con),
            "caveats": [*CAVEATS, quality.campaign_window_caption(quality.campaign_window(con))],
            "recommendation": "Do not scale spend on the strength of this change. Run a randomized pilot first.",
            "needs_human_review": True}


def funnel(con: duckdb.DuckDBPyConnection, period: Period) -> dict[str, Any]:
    """Stage counts AND their overlap. The overlap shows the stages are not a sequence."""
    row = con.execute(
        """WITH t AS (SELECT DISTINCT account_id FROM targeting WHERE target_date >= $start AND target_date < $end),
        c AS (SELECT DISTINCT account_id FROM calls WHERE call_status = 'ANSWERED' AND event_at >= $start AND event_at < $end),
        r AS (SELECT DISTINCT account_id FROM digital_events WHERE event_type IN ('REPLIED', 'CLICKED', 'PAYMENT_CLICK')
              AND event_at >= $start AND event_at < $end),
        p AS (SELECT DISTINCT account_id FROM payments WHERE payment_status = 'SUCCESS' AND event_at >= $start AND event_at < $end)
        SELECT (SELECT COUNT(*) FROM t), (SELECT COUNT(*) FROM c), (SELECT COUNT(*) FROM r), (SELECT COUNT(*) FROM p),
          (SELECT COUNT(*) FROM t JOIN c USING (account_id)),
          (SELECT COUNT(*) FROM t JOIN p USING (account_id)),
          (SELECT COUNT(*) FROM t JOIN c USING (account_id) JOIN p USING (account_id)),
          (SELECT COUNT(*) FROM p WHERE account_id IN (SELECT account_id FROM t UNION SELECT account_id FROM c))""",
        {"start": period.start, "end": period.end},
    ).fetchone()
    keys = ("targeted", "answered_call", "digital_response", "paid", "targeted_and_contacted",
            "targeted_and_paid", "targeted_contacted_and_paid", "paid_and_targeted_or_contacted")
    result = dict(zip(keys, row))
    result["paid_neither_targeted_nor_contacted"] = result["paid"] - result["paid_and_targeted_or_contacted"]
    result["period"] = period.label
    result["warning"] = funnel_statement(result)
    return result


def funnel_statement(counts: dict[str, Any]) -> str:
    """Describe payer overlap from the counts actually observed; never a fixed conclusion."""
    base = ("Stages are measured independently, so this is not a sequential funnel and stage-to-stage "
            "conversion is not shown. Same-month overlap does not show that targeting or contact came before "
            "payment, or caused it.")
    paid, reached = counts.get("paid"), counts.get("paid_and_targeted_or_contacted")
    if paid is None or reached is None:
        return base + " Payer overlap could not be calculated because counts are missing."
    if paid == 0:
        return base + " No account made a successful payment in the period, so there is no payer overlap to describe."
    if not counts.get("targeted") and not counts.get("answered_call"):
        return base + (" The period has no targeting records and no answered calls, so whether payers were "
                       "reached cannot be assessed from this data.")
    neither = paid - reached
    share = reached / paid
    if reached * 2 > paid:
        lead = f"Most payers ({reached:,} of {paid:,}, {share:.1%}) were targeted or had an answered call in the period."
    elif reached * 2 < paid:
        lead = (f"Most payers ({neither:,} of {paid:,}, {1 - share:.1%}) were neither targeted nor reached by an "
                f"answered call in the period.")
    else:
        lead = (f"Exactly half of payers ({reached:,} of {paid:,}) were targeted or had an answered call in the period; "
                f"the other half were not.")
    return lead + " " + base


def segmentation(con: duckdb.DuckDBPyConnection, period: Period, dimension: str) -> dict[str, Any]:
    """Governed cohort summaries by account attributes or campaign channel.

    Campaign channel populations can overlap. Observed conversion is an overlap
    of targeting and payment in the month, and carries no causal interpretation.
    """
    if dimension not in {"loan_type", "risk_segment", "campaign_channel", "recommended_channel"}:
        raise ValueError("Unsupported segmentation dimension")
    reg = semantic.registry()
    targets = reg.calculate(con, "targeted_accounts", period, dimension).records()
    conversion = {r[dimension]: r["value"] for r in reg.calculate(con, "payment_conversion", period, dimension).records()}
    return {"period": period.label, "dimension": dimension,
            "rows": [{"segment": row[dimension], "targeted_accounts": row["value"],
                      "same_month_payment_conversion": conversion.get(row[dimension])} for row in targets],
            "limitations": "Static account attributes. Different segment populations and exposure. Campaign groups can overlap. Same-month overlap does not establish event order or campaign effect."}


def insights_markdown(con: duckdb.DuckDBPyConnection, a: Period, b: Period) -> str:
    """Exportable executive report, built only from calculated values."""
    from . import experiment

    rc, fn, pilot = root_cause(con, a, b), funnel(con, b), experiment.pilot_design(con)
    lines = [f"# Collections insight report: {a.label} to {b.label}", "",
             "_Generated from calculated values. Human review required before any decision._", "", "## Findings"]
    lines += [f"- **{f['type'].title()}:** {f['text']}" for f in rc["findings"]]
    lines += ["", "## Decomposition of the change in gross recovery", "",
              "| View | Volume effect | Rate effect |", "|---|---|---|"]
    lines += [f"| {d['name']} | {format_value(d['volume_effect'], 'INR')} | {format_value(d['rate_effect'], 'INR')} |"
              for d in rc["decompositions"]]
    lines += ["", f"## Reach and overlap ({fn['period']})",
              f"Targeted {fn['targeted']:,}; answered call {fn['answered_call']:,}; paid {fn['paid']:,}; "
              f"all three {fn['targeted_contacted_and_paid']:,}. {fn['warning']}",
              "", "## Recommended next action", rc["recommendation"],
              f"{pilot['sizing_note']} This pilot is proposed, not run.",
              "", "## Limitations"]
    lines += [f"- {c}" for c in rc["caveats"]]
    lines += [f"- {risk}" for risk in pilot["risks"]]
    for dimension in ("loan_type", "risk_segment", "campaign_channel"):
        segments = segmentation(con, b, dimension)
        lines += ["", f"## {dimension.replace('_', ' ').title()}", "",
                  "| Segment | Targeted accounts | Same-month payment conversion |", "|---|---|---|"]
        lines += [f"| {row['segment']} | {row['targeted_accounts']:,} | {row['same_month_payment_conversion']:.2%} |"
                  for row in segments["rows"]]
        lines += ["", segments["limitations"]]
    lines += ["", "## Segment contribution to gross recovery change", "",
              "| Dimension | Segment | Change in INR | Share of total change |", "|---|---|---|---|"]
    for dimension, rows in rc["segments"].items():
        for row in rows:
            share = "undefined" if row["share_of_total_change"] is None else f"{row['share_of_total_change']:.2%}"
            lines.append(f"| {dimension} | {row['segment']} | {row['change']:,.2f} | {share} |")
    return "\n".join(lines) + "\n"


ASSOCIATION_WINDOW_DAYS = 7
ASSOCIATION_CAVEAT = (
    "This is an observed association, not a causal effect: accounts are not randomly assigned to channels, "
    "payments can happen without any touch, and accounts touched on several channels count in each of them.")


def channel_association(con: duckdb.DuckDBPyConnection, period: Period) -> dict[str, Any]:
    """Share of touched accounts that paid within 7 days of a touch, per touch channel.

    Same definitions as sql/05_metrics/04_channel_conversion_v2.sql: calls (CALL), digital events
    DELIVERED/READ/CLICKED (SMS, WHATSAPP) and field visits (FIELD); touches inside the period and at
    least 7 days before the data end, so every touch has a complete outcome window. Association only.
    """
    import datetime as dt

    last_eligible = dt.datetime.combine(semantic.DATA_END, dt.time()) - dt.timedelta(days=ASSOCIATION_WINDOW_DAYS)
    sql = f"""WITH touches AS (
        SELECT account_id, 'CALL' AS channel, event_at AS touch_at FROM calls
        UNION ALL SELECT account_id, channel, event_at FROM digital_events WHERE event_type IN ('DELIVERED', 'READ', 'CLICKED')
        UNION ALL SELECT account_id, 'FIELD', event_at FROM field_visits
    ), eligible AS (
        SELECT * FROM touches WHERE touch_at >= $start AND touch_at < $end AND touch_at <= $last_eligible
    ), converted AS (
        SELECT DISTINCT e.channel, e.account_id FROM eligible e JOIN payments p ON p.account_id = e.account_id
        WHERE p.payment_status = 'SUCCESS' AND p.event_at >= e.touch_at
          AND p.event_at <= e.touch_at + INTERVAL {ASSOCIATION_WINDOW_DAYS} DAY
    ), channels_per_account AS (
        SELECT account_id, COUNT(DISTINCT channel) AS channels FROM eligible GROUP BY account_id
    )
    SELECT e.channel, COUNT(DISTINCT e.account_id) AS touched_accounts,
           COUNT(DISTINCT c.account_id) AS converted_accounts,
           COUNT(DISTINCT CASE WHEN m.channels > 1 THEN e.account_id END) AS multi_channel_accounts
    FROM eligible e
    LEFT JOIN converted c ON c.channel = e.channel AND c.account_id = e.account_id
    JOIN channels_per_account m ON m.account_id = e.account_id
    GROUP BY e.channel ORDER BY e.channel"""
    rows = con.execute(sql, {"start": period.start, "end": period.end, "last_eligible": last_eligible}).fetchall()
    channels = [{"channel": ch, "touched_accounts": t, "converted_accounts": c, "multi_channel_accounts": m,
                 "conversion_rate": (c / t) if t else None} for ch, t, c, m in rows]
    return {"period": period.label, "window_days": ASSOCIATION_WINDOW_DAYS,
            "eligible_touches_until": min(last_eligible.date(), period.end - dt.timedelta(days=1)).isoformat(),
            "definition": "Accounts with a SUCCESS payment within 7 days after a touch on the channel, divided by "
                          "accounts touched on the channel in the period.",
            "channels": channels, "caveat": ASSOCIATION_CAVEAT, "executed_sql": [sql]}
