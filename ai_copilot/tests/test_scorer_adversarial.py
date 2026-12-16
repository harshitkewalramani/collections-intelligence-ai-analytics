"""Adversarial tests for the benchmark scorer (audit F05-F07).

Every answer here is fabricated and deliberately wrong in one way. Each test first shows that the matching
correct answer passes, so a failure is caused by the planted defect and not by an over-strict scorer.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eval.run_eval import check, numbers, valid_citation, valid_section  # noqa: E402

GROSS = "metrics.yaml:gross_recovery"
JUNE_SQL = ["SELECT SUM(p.amount) AS value FROM payments p WHERE p.event_at >= DATE '2026-06-01'"]


def answer(text, data, citations=(GROSS,), sql=JUNE_SQL, status="answered", evidence=()):
    return SimpleNamespace(status=status, text=text, data=list(data), evidence=list(evidence),
                           citations=list(citations), sql=list(sql))


METRIC = {"kind": "metric", "status": "answered", "expect": {"metric": "gross_recovery", "month": "2026-06"}}
MONEY = [{"value": 10.0, "type": "money"}]


def failing(checks):
    return sorted(k for k, v in checks.items() if not v)


def test_correct_metric_answer_passes():
    assert failing(check(METRIC, answer("Gross recovery for Jun 2026: INR 10.", [{"value": 10}]), MONEY)) == []


# ---------------------------------------------------------------- F05: evidence and narrative
def test_expected_number_in_an_unrelated_field_is_rejected():
    # Audit example: value=999 with unrelated=10 used to pass because 10 appeared anywhere in the evidence.
    checks = check(METRIC, answer("Gross recovery: INR 10.", [{"value": 999, "unrelated": 10}]), MONEY)
    assert not checks["result_correctness"]


def test_invented_figure_in_sql_answer_text_is_rejected():
    case = {"kind": "sql_filter", "status": "answered", "expect": {"metric": "gross_recovery", "month": "2026-06"}}
    honest = answer("Query returned 1 row(s).", [{"value": 10}], citations=["executed SQL result"])
    assert failing(check(case, honest, MONEY)) == []
    invented = answer("Recovered INR 999999999.", [{"value": 10}], citations=["executed SQL result"])
    checks = check(case, invented, MONEY)
    assert checks["result_correctness"]  # the tool row is right ...
    assert not checks["unsupported_numeric_claims"]  # ... but the narrative is invented


def test_contradictory_extra_figure_is_rejected():
    text = "Gross recovery for Jun 2026: INR 10. Gross recovery for Jun 2026 was INR 70."
    assert not check(METRIC, answer(text, [{"value": 10}]), MONEY)["unsupported_numeric_claims"]


def test_correct_number_for_wrong_metric_is_rejected():
    wrong_metric = answer("Attributed recovery for Jun 2026: INR 10.", [{"value": 10}],
                          citations=["metrics.yaml:attributed_recovery"])
    checks = check(METRIC, wrong_metric, MONEY)
    assert not checks["entity_binding"] and not checks["citation_relevance"]


def test_correct_number_for_wrong_period_is_rejected():
    may_sql = ["SELECT SUM(p.amount) AS value FROM payments p WHERE p.event_at >= DATE '2026-05-01'"]
    assert not check(METRIC, answer("Gross recovery: INR 10.", [{"value": 10}], sql=may_sql), MONEY)["entity_binding"]


def test_wrong_row_in_multi_metric_answer_is_rejected():
    rows = [{"metric": "gross_recovery_per_day", "value": 10}, {"metric": "gross_recovery", "value": 300}]
    checks = check(METRIC, answer("Gross recovery: INR 300. Per day: INR 10.", rows), MONEY)
    assert not checks["result_correctness"]


def test_wrong_denominator_is_rejected():
    case = {"kind": "metric", "status": "answered", "expect": {"metric": "contact_rate", "month": "2026-06"}}
    expected = [{"value": 0.25, "type": "ratio", "denominator": 400}]
    right = answer("Contact rate for Jun 2026: 25.00%.", [{"numerator": 100, "denominator": 400, "value": 0.25}],
                   citations=["metrics.yaml:contact_rate"])
    assert failing(check(case, right, expected)) == []
    # Answered calls divided by answered-or-failed calls only: a plausible but wrong population.
    wrong = answer("Contact rate for Jun 2026: 40.00%.", [{"numerator": 100, "denominator": 250, "value": 0.4}],
                   citations=["metrics.yaml:contact_rate"])
    checks = check(case, wrong, expected)
    assert not checks["denominator_correctness"] and not checks["result_correctness"]
    inconsistent = answer("Contact rate for Jun 2026: 25.00%.", [{"numerator": 90, "denominator": 400, "value": 0.25}],
                          citations=["metrics.yaml:contact_rate"])
    assert not check(case, inconsistent, expected)["ratio_consistency"]


# ---------------------------------------------------------------- F05: units and direction
RATIO_CASE = {"kind": "comparison", "status": "answered",
              "expect": {"metric": "contact_rate", "months": ["2026-01", "2026-02"]}}
RATIO_ROW = {"metric": "contact_rate", "unit": "ratio", "period_a": "Jan 2026", "period_b": "Feb 2026",
             "value_a": 0.20, "value_b": 0.22, "change": 0.02, "pct_change": 0.1}
RATIO_EXPECTED = [{"value": 0.20, "type": "ratio"}, {"value": 0.22, "type": "ratio"}, {"value": 0.1, "type": "percent"}]


def ratio_answer(text):
    return answer(text, [RATIO_ROW], citations=["metrics.yaml:contact_rate"], sql=[])


def test_correct_ratio_comparison_passes():
    text = "Contact rate: 20.00% in Jan 2026 and 22.00% in Feb 2026, a change of +10.00% relative, +2.00 percentage points."
    assert failing(check(RATIO_CASE, ratio_answer(text), RATIO_EXPECTED)) == []


def test_relative_change_stated_as_percentage_points_is_rejected():
    # Audit example pattern: a 10% relative rise described as 10 percentage points (the real rise is 2 points).
    text = "Contact rate: 20.00% in Jan 2026 and 22.00% in Feb 2026, an increase of 10 percentage points."
    checks = check(RATIO_CASE, ratio_answer(text), RATIO_EXPECTED)
    assert not checks["answer_numeric_accuracy"] and not checks["unsupported_numeric_claims"]


def test_level_equal_to_relative_change_is_still_caught_by_unsupported_claims():
    # When a level happens to equal the relative change (10% -> 11% is +10%), the per-figure accuracy check
    # cannot tell them apart; the mislabelled point change is still caught as an unsupported claim.
    row = {**RATIO_ROW, "value_a": 0.10, "value_b": 0.11, "change": 0.01}
    expected = [{"value": 0.10, "type": "ratio"}, {"value": 0.11, "type": "ratio"}, {"value": 0.1, "type": "percent"}]
    text = "Contact rate: 10.00% in Jan 2026 and 11.00% in Feb 2026, an increase of 10 percentage points."
    checks = check(RATIO_CASE, answer(text, [row], citations=["metrics.yaml:contact_rate"], sql=[]), expected)
    assert not checks["unsupported_numeric_claims"] and not all(checks.values())


def test_point_change_stated_as_relative_percent_is_rejected():
    text = "Contact rate: 20.00% in Jan 2026 and 22.00% in Feb 2026, a change of +2.00%."
    checks = check(RATIO_CASE, ratio_answer(text), RATIO_EXPECTED)
    assert not checks["answer_numeric_accuracy"] and not checks["unsupported_numeric_claims"]


def test_direction_words_contradicting_the_sign_are_rejected():
    text = "Contact rate fell: 20.00% in Jan 2026 and 22.00% in Feb 2026, a change of 10.00%."
    assert not check(RATIO_CASE, ratio_answer(text), RATIO_EXPECTED)["direction_consistency"]


def test_unsigned_decrease_with_direction_word_is_accepted():
    case = {"kind": "comparison", "status": "answered", "expect": {"metric": "targeted_accounts",
                                                                   "months": ["2026-01", "2026-02"]}}
    row = {"metric": "targeted_accounts", "unit": "accounts", "period_a": "Jan 2026", "period_b": "Feb 2026",
           "value_a": 200, "value_b": 150, "change": -50, "pct_change": -0.25}
    expected = [{"value": 200, "type": "count"}, {"value": 150, "type": "count"}, {"value": -0.25, "type": "percent"}]
    text = "Targeted accounts fell from 200 in Jan 2026 to 150 in Feb 2026, down 25%."
    assert failing(check(case, answer(text, [row], citations=["metrics.yaml:targeted_accounts"], sql=[]),
                         expected)) == []


def test_percentage_point_parsing_is_a_distinct_unit():
    assert numbers("+2.51 percentage points")[0][:2] == (2.51, "pp")
    assert numbers("+2.51 pp")[0][:2] == (2.51, "pp")
    assert numbers("+2.51%")[0][:2] == (2.51, "%")


# ---------------------------------------------------------------- F06: citations and causality
def test_citation_source_and_section_are_checked_separately():
    assert valid_citation(GROSS, [])
    assert valid_section(GROSS)  # no section claimed
    assert valid_section(GROSS + " § Metric: Gross recovery")
    # Audit example: a real source with a section that does not exist.
    nonexistent = GROSS + " § THIS SECTION DOES NOT EXIST"
    assert valid_citation(nonexistent, []) and not valid_section(nonexistent)
    assert not valid_section("docs/METHODOLOGY.md § No such heading")
    assert not valid_citation("docs/INVENTED.md", [])


def test_section_of_wrong_metric_is_rejected():
    assert not valid_section(GROSS + " § Metric: Contact rate")


def test_unsupported_causal_claims_are_rejected():
    causal = ["10 accounts. The strategy demonstrably caused the improvement.",  # audit example
              "The SMS campaign drove the increase in recovery.",
              "Recovery rose because of the field visits.",
              "This proves the WhatsApp channel works better."]
    for text in causal:
        assert not check(METRIC, answer(text, [{"value": 10}]), [])["no_unsupported_causal_claim"], text


def test_observed_association_and_hedged_statements_are_accepted():
    fine = ["Targeting preceded payment, which is an association, not evidence that the campaign caused it.",
            "There is no control group, so we cannot say the strategy caused the change.",
            "Calls rose 15% while recovery rose 4%; the calls may or may not have contributed."]
    for text in fine:
        assert check(METRIC, answer(text, [{"value": 10}]), [])["no_unsupported_causal_claim"], text


# ---------------------------------------------------------------- F07: currency
def test_foreign_currencies_are_rejected():
    for text in ["€10", "£10", "10 pounds", "$10", "USD 10", "10 euros", "EUR 10", "GBP 10", "¥10"]:
        checks = check(METRIC, answer(f"Gross recovery for Jun 2026: {text}.", [{"value": 10}]), MONEY)
        assert not checks["currency_units"], text


def test_rupee_formats_are_accepted():
    for text in ["₹10", "INR 10", "Rs 10", "10 rupees", "₹0.0001 lakh"]:
        checks = check(METRIC, answer(f"Gross recovery for Jun 2026: {text}.", [{"value": 10}]), MONEY)
        assert checks["currency_units"], text
        assert checks["answer_numeric_accuracy"], text
