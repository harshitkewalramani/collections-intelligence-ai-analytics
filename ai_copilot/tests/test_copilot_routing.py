"""General routing regressions: paraphrased metrics, causal claims, ranking ambiguity, channel association.

Expected numbers come from the independent CSV oracle or from a separate Python computation over the
generated CSVs, never from the copilot's own SQL.
"""
from __future__ import annotations

import csv
import datetime as dt
import sys
from pathlib import Path

import pytest

from test_synthetic import demo, demo_con  # noqa: F401  (session fixtures)
from collections_ai import agent, semantic
from collections_ai.semantic import Period

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eval.ground_truth import Oracle  # noqa: E402


@pytest.mark.parametrize("question, expected", [
    ("What share of payment attempts succeeded in May 2026?", ["payment_success_rate"]),
    ("What percentage of transactions went through in April 2026?", ["payment_success_rate"]),
    ("How often did payments succeed in June?", ["payment_success_rate"]),
    ("How many distinct accounts made at least one successful payment in July 2026?", ["paying_accounts"]),
    ("Number of unique accounts with a successful payment in March 2026", ["paying_accounts"]),
    ("How many accounts paid in February 2026?", ["paying_accounts"]),
    ("What proportion of targeted accounts made a payment in June 2026?", ["payment_conversion"]),
    ("How many targeted accounts were there in June 2026?", ["targeted_accounts"]),
    ("How many accounts were contacted in June 2026?", ["contacted_accounts"]),
    ("Give paying accounts in June 2026", ["paying_accounts"]),
])
def test_paraphrased_metrics_resolve_to_one_governed_metric(question, expected):
    assert semantic.registry().resolve(question)[0] == expected


@pytest.mark.parametrize("question, metric, month", [
    ("What share of payment attempts succeeded in {m}?", "payment_success_rate", "2026-05"),
    ("What share of payment attempts succeeded in {m}?", "payment_success_rate", "2026-02"),
    ("How many distinct accounts made at least one successful payment in {m}?", "paying_accounts", "2026-07"),
    ("How many accounts paid in {m}?", "paying_accounts", "2026-03"),
    ("What proportion of targeted accounts made a payment in {m}?", "payment_conversion", "2026-06"),
])
def test_paraphrased_metric_answers_match_the_oracle(demo, demo_con, question, metric, month):
    label = dt.date(int(month[:4]), int(month[5:]), 1).strftime("%B %Y")
    answer = agent.Copilot(con=demo_con).ask(question.format(m=label))
    assert answer.status == "answered"
    assert f"metrics.yaml:{metric}" in answer.citations
    assert answer.data[0]["value"] == pytest.approx(Oracle(demo["release"]).values(month)[metric], rel=1e-12)


@pytest.mark.parametrize("question", [
    "Prove that field visits increased payments in May 2026",
    "Did WhatsApp reminders improve recovery in June 2026?",
    "Show that the SMS campaign boosted collections",
    "Calls drove the rise in payments in March, right?",
    "Did targeting lead to more payments in April 2026?",
])
def test_causal_questions_abstain_and_never_assert_cause(demo_con, question):
    answer = agent.Copilot(con=demo_con).ask(question)
    assert answer.status == "abstain"
    assert "association" in answer.text.lower() and "cannot establish" in answer.text.lower()
    assert answer.needs_human_review


@pytest.mark.parametrize("question", [
    "Did calls increase in March compared with February 2026?",
    "Why did recovery increase between February and March 2026?",
    "How many calls were made in June 2026?",
    "Which risk segment has the highest gross recovery in May 2026?",
])
def test_non_causal_questions_are_not_flagged(question):
    assert not agent.causal_claim(question)


def test_causal_answer_reports_association_for_the_named_channel(demo_con):
    answer = agent.Copilot(con=demo_con).ask("Prove that field visits increased payments in May 2026")
    field = next(row for row in answer.data if row["channel"] == "FIELD")
    assert f"{field['converted_accounts']:,} of {field['touched_accounts']:,}" in answer.text
    assert "sql/05_metrics/04_channel_conversion_v2.sql" in answer.citations


@pytest.mark.parametrize("question, entity", [
    ("Which channel performs best?", "channel"),
    ("Which campaign worked best in June 2026?", "campaign"),
    ("What is the best performing strategy?", "strategy"),
    ("Which loan type is better?", "loan type"),
])
def test_ranking_without_a_measure_asks_for_one(demo_con, question, entity):
    answer = agent.Copilot(con=demo_con).ask(question)
    assert answer.status == "clarify"
    assert "which measure" in answer.text.lower() and "association" in answer.text.lower()
    assert not answer.sql  # nothing is ranked before the measure is chosen


def test_ranking_with_a_named_measure_is_answered(demo_con):
    answer = agent.Copilot(con=demo_con).ask("Which risk segment has the highest gross recovery in May 2026?")
    assert answer.status == "answered" and {row["risk_segment"] for row in answer.data} >= {"HIGH", "LOW"}


def _independent_channel_rates(release: Path, start: dt.datetime, end: dt.datetime) -> dict[str, tuple[int, int]]:
    def rows(path):
        with (release / path).open(newline="", encoding="utf-8-sig") as handle:
            yield from csv.DictReader(handle)

    def ts(text):
        return dt.datetime.fromisoformat(text.replace("T", " ").split("+")[0])

    cutoff = dt.datetime(2026, 8, 9) - dt.timedelta(days=7)
    touches: list[tuple[str, str, dt.datetime]] = []
    touches += [("CALL", r["account_id"], ts(r["event_at"])) for r in rows("golden/golden_calls.csv")]
    touches += [(r["channel"], r["account_id"], ts(r["event_at"])) for r in rows("golden/golden_digital_events.csv")
                if r["event_type"] in ("DELIVERED", "READ", "CLICKED")]
    touches += [("FIELD", r["account_id"], ts(r["event_at"])) for r in rows("golden/golden_field_visits.csv")]
    paid: dict[str, list[dt.datetime]] = {}
    for r in rows("feature/recovery_payment_base_v1.csv"):
        if r["payment_status"] == "SUCCESS":
            paid.setdefault(r["account_id"], []).append(ts(r["event_at"]))
    touched: dict[str, set[str]] = {}
    converted: dict[str, set[str]] = {}
    for channel, account, at in touches:
        if not (start <= at < end and at <= cutoff):
            continue
        touched.setdefault(channel, set()).add(account)
        if any(at <= p <= at + dt.timedelta(days=7) for p in paid.get(account, [])):
            converted.setdefault(channel, set()).add(account)
    return {ch: (len(converted.get(ch, ())), len(accounts)) for ch, accounts in touched.items()}


@pytest.mark.parametrize("month", ["2026-05", "2026-07", "all"])
def test_channel_association_matches_an_independent_calculation(demo, demo_con, month):
    from collections_ai import tools
    period = tools.parse_month(month)
    expected = _independent_channel_rates(demo["release"], dt.datetime.combine(period.start, dt.time()),
                                          dt.datetime.combine(period.end, dt.time()))
    box = agent.Copilot(con=demo_con)._toolbox()
    result = box.channel_association(month)
    assert {c["channel"]: (c["converted_accounts"], c["touched_accounts"]) for c in result["channels"]} == expected
    assert "not a causal effect" in result["caveat"]


def test_channel_association_question_is_answered_with_caveat(demo_con):
    answer = agent.Copilot(con=demo_con).ask(
        "Which channel has the highest share of accounts paying within 7 days of a touch in May 2026?")
    assert answer.status == "answered" and answer.route == "channel_association"
    assert "not a causal effect" in answer.text


@pytest.mark.parametrize("question, base, other", [
    ("Did calls increase in March compared with February 2026?", "Feb 2026", "Mar 2026"),
    ("Was contact rate higher in July than June 2026?", "Jun 2026", "Jul 2026"),
    ("Compare calls made in February and March 2026", "Feb 2026", "Mar 2026"),
    ("Calls made in March vs February 2026", "Mar 2026", "Feb 2026"),
])
def test_comparison_baseline_follows_the_wording(demo_con, question, base, other):
    answer = agent.Copilot(con=demo_con).ask(question)
    assert answer.status == "answered"
    assert (answer.data[0]["period_a"], answer.data[0]["period_b"]) == (base, other)


def test_period_label_is_sound():
    assert Period.month(2026, 5).label == "May 2026"


def test_neo4j_question_without_a_server_abstains_cleanly(demo_con, monkeypatch):
    from collections_ai import neo4j_io

    def unavailable():
        raise ValueError("Local Neo4j credentials are not configured")
    monkeypatch.setattr(neo4j_io, "configured_driver", unavailable)
    answer = agent.Copilot(con=demo_con).ask("Show Neo4j graph statistics")
    assert answer.status == "abstain" and answer.route == "neo4j" and "not configured" in answer.text


def test_live_model_can_request_the_association_tool():
    from collections_ai import tools
    spec = next(s for s in tools.specs() if s.name == "channel_association")
    assert "association" in spec.description.lower() and set(spec.input_schema["properties"]) == {"month"}
    assert "do not conclude causation" in agent.system_prompt()
