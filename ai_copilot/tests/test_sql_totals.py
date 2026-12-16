"""Deterministic totals for grouped run_sql results, so a model never adds rows itself.

The hallucination detector is unchanged: these tests show a correct total is grounded only because the
tool now returns it, and that wrong totals and totals of non-additive columns are still flagged.
"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from collections_ai import agent, tools
from test_llm import copilot_with, reply, tool_use

SQL = ("SELECT payment_method, COUNT(*) AS successful_payments, SUM(amount) AS recovered, "
       "COUNT(DISTINCT account_id) AS paying_accounts, AVG(amount) AS mean_amount "
       "FROM payments WHERE payment_status = 'SUCCESS' AND event_at >= '2026-07-01' AND event_at < '2026-08-01' "
       "GROUP BY payment_method ORDER BY payment_method")


@pytest.mark.parametrize("sql, expected", [
    ("SELECT m, SUM(a) AS s, COUNT(*) AS n FROM t GROUP BY m", {"s", "n"}),
    ("SELECT m, COUNT(*) FILTER (WHERE ok) AS good FROM t GROUP BY m", {"good"}),
    ("SELECT m, COUNT(x) AS n FROM t GROUP BY m", {"n"}),
    ("SELECT m, COUNT(DISTINCT a) AS n FROM t GROUP BY m", set()),
    ("SELECT m, AVG(a) AS v, MIN(a) AS lo, MAX(a) AS hi FROM t GROUP BY m", set()),
    ("SELECT m, SUM(a) / COUNT(*) AS ratio FROM t GROUP BY m", set()),
    ("SELECT m, SUM(a) OVER () AS running FROM t", set()),
    ("SELECT SUM(a) AS s FROM t", set()),                         # no GROUP BY: a single row needs no total
    ("SELECT m, SUM(a) AS s FROM t GROUP BY m UNION ALL SELECT m, SUM(a) FROM u GROUP BY m", set()),
    ("not sql at all (", set()),
])
def test_only_additive_aggregates_get_totals(sql, expected):
    assert tools.additive_columns(sql) == expected


def test_totals_are_exact_decimal_sums_with_varied_values():
    rows = [{"g": "a", "n": 12, "s": Decimal("1.10")}, {"g": "b", "n": 7, "s": Decimal("2.25")},
            {"g": "c", "n": 30, "s": Decimal("0.05")}]
    out = tools.verified_totals("SELECT g, COUNT(*) AS n, SUM(x) AS s FROM t GROUP BY g", ["g", "n", "s"], rows, False)
    assert out["totals"] == {"n": 49, "s": 3.4} and out["rows_summed"] == 3   # no float drift such as 3.4000000000000004


def test_no_totals_when_truncated_single_row_or_null_values():
    sql = "SELECT g, SUM(x) AS s FROM t GROUP BY g"
    two = [{"g": "a", "s": 5}, {"g": "b", "s": 9}]
    assert tools.verified_totals(sql, ["g", "s"], two, truncated=True) is None
    assert tools.verified_totals(sql, ["g", "s"], two[:1], truncated=False) is None
    assert tools.verified_totals(sql, ["g", "s"], [{"g": "a", "s": None}, {"g": "b", "s": 9}], False) is None


def test_run_sql_totals_match_an_independent_ungrouped_query(con):
    result = tools.Toolbox(con, graph_loader=lambda: None, kb_loader=lambda: None).run_sql(SQL)
    totals = result["verified_totals"]["totals"]
    count, amount = con.execute("SELECT COUNT(*), SUM(amount) FROM payments WHERE payment_status = 'SUCCESS' "
                                "AND event_at >= '2026-07-01' AND event_at < '2026-08-01'").fetchone()
    assert totals["successful_payments"] == count
    assert Decimal(str(totals["recovered"])) == amount
    assert "paying_accounts" not in totals and "mean_amount" not in totals
    assert result["verified_totals"]["rows_summed"] == len(result["rows"]) >= 2


def test_detector_still_needs_the_total_in_tool_output(con):
    result = tools.Toolbox(con, graph_loader=lambda: None, kb_loader=lambda: None).run_sql(SQL)
    total = result["verified_totals"]["totals"]["successful_payments"]
    text = f"There were {total:,} successful payments in July 2026."
    without = {k: v for k, v in result.items() if k != "verified_totals"}
    assert agent.unsupported_numbers(text, [json.dumps(without)]) == [f"{total:,}"]  # unchanged detector flags it
    assert agent.unsupported_numbers(text, [json.dumps(result)]) == []                 # grounded by the verified total


QUESTION = "For July 2026, summarize successful payments and recovered rupees by payment method, showing the SQL."


def _totals(con):
    return tools.Toolbox(con, graph_loader=lambda: None, kb_loader=lambda: None).run_sql(SQL)["verified_totals"]


def test_model_stating_verified_totals_is_answered(con):
    v = _totals(con)
    text = (f"Across {v["rows_summed"]} payment methods there were {v['totals']['successful_payments']:,} successful payments "
            f"totalling INR {v['totals']['recovered']:,.2f} in July 2026.")
    bot, _ = copilot_with(con, reply(tool_use("run_sql", {"sql": SQL}, "u1"), stop="tool_use"),
                          reply(tool_use("submit_answer", {"status": "answered", "text": text}, "u2"), stop="tool_use"))
    answer = bot.ask(QUESTION)
    assert answer.status == "answered" and answer.warnings == [], (answer.status, answer.text, answer.route, answer.trace)


@pytest.mark.parametrize("offset", [40, -3, 1000])
def test_wrong_total_is_still_flagged(con, offset):
    wrong = _totals(con)["totals"]["successful_payments"] + offset
    text = f"There were {wrong:,} successful payments in July 2026."
    submit = reply(tool_use("submit_answer", {"status": "answered", "text": text}, "u2"), stop="tool_use")
    bot, _ = copilot_with(con, reply(tool_use("run_sql", {"sql": SQL}, "u1"), stop="tool_use"), *[submit] * 8)
    answer = bot.ask(QUESTION)
    assert answer.status == "abstain" and any(f"{wrong:,}" in w for w in answer.warnings)


FULL_PERIOD = ("SELECT payment_method, COUNT(DISTINCT account_id) AS paying_accounts, SUM(amount) AS recovered "
               "FROM payments WHERE payment_status = 'SUCCESS' GROUP BY payment_method ORDER BY payment_method")


def test_total_of_a_non_additive_column_is_still_flagged(con):
    result = tools.Toolbox(con, graph_loader=lambda: None, kb_loader=lambda: None).run_sql(FULL_PERIOD)
    assert "paying_accounts" not in result["verified_totals"]["totals"]
    summed_distinct = sum(r["paying_accounts"] for r in result["rows"])  # counts multi-method accounts twice
    true_distinct = con.execute("SELECT COUNT(DISTINCT account_id) FROM payments WHERE payment_status = 'SUCCESS'").fetchone()[0]
    assert summed_distinct > true_distinct   # precondition: the naive sum really is wrong on this data
    text = f"{summed_distinct:,} accounts paid in 2026."
    submit = reply(tool_use("submit_answer", {"status": "answered", "text": text}, "u2"), stop="tool_use")
    bot, _ = copilot_with(con, reply(tool_use("run_sql", {"sql": FULL_PERIOD}, "u1"), stop="tool_use"), *[submit] * 8)
    answer = bot.ask("Summarize paying accounts and recovered rupees by payment method across all months, showing the SQL.")
    assert answer.status == "abstain" and any(f"{summed_distinct:,}" in w for w in answer.warnings), answer.warnings


def test_system_prompt_forbids_model_arithmetic():
    prompt = agent.system_prompt()
    assert "verified_totals" in prompt and "Never add, subtract or average result rows yourself" in prompt
