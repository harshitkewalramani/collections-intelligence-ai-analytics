"""The funnel caveat describes the observed payer overlap instead of a fixed claim (audit F12)."""
from __future__ import annotations

import csv

import duckdb
import pytest

from collections_ai import analysis, data, synthetic
from collections_ai.semantic import Period

MARCH = Period.month(2026, 3)


def database(targeted=(), answered=(), paid=()):
    con = duckdb.connect()
    con.execute("CREATE TABLE targeting (account_id VARCHAR, target_date DATE)")
    con.execute("CREATE TABLE calls (account_id VARCHAR, call_status VARCHAR, event_at TIMESTAMP)")
    con.execute("CREATE TABLE digital_events (account_id VARCHAR, event_type VARCHAR, event_at TIMESTAMP)")
    con.execute("CREATE TABLE payments (account_id VARCHAR, payment_status VARCHAR, event_at TIMESTAMP)")
    for a in targeted:
        con.execute("INSERT INTO targeting VALUES (?, DATE '2026-03-05')", [a])
    for a in answered:
        con.execute("INSERT INTO calls VALUES (?, 'ANSWERED', TIMESTAMP '2026-03-06 10:00:00')", [a])
    for a in paid:
        con.execute("INSERT INTO payments VALUES (?, 'SUCCESS', TIMESTAMP '2026-03-07 10:00:00')", [a])
    con.execute("INSERT INTO payments VALUES ('Z', 'FAILED', TIMESTAMP '2026-03-07 10:00:00')")  # never a payer
    return con


def test_most_payers_reached():
    result = analysis.funnel(database(targeted="AB", answered="C", paid="ABCD"), MARCH)
    assert (result["paid"], result["paid_and_targeted_or_contacted"]) == (4, 3)
    assert result["warning"].startswith("Most payers (3 of 4, 75.0%) were targeted or had an answered call")


def test_most_payers_not_reached():
    result = analysis.funnel(database(targeted="A", paid="ABCD"), MARCH)
    assert result["paid_neither_targeted_nor_contacted"] == 3
    assert result["warning"].startswith("Most payers (3 of 4, 75.0%) were neither targeted nor reached")


def test_equal_split():
    result = analysis.funnel(database(targeted="A", answered="B", paid="ABCD"), MARCH)
    assert result["warning"].startswith("Exactly half of payers (2 of 4)")


def test_no_payers():
    result = analysis.funnel(database(targeted="AB", answered="C"), MARCH)
    assert result["paid"] == 0 and "No account made a successful payment" in result["warning"]
    assert "Most payers" not in result["warning"]


def test_missing_targeting_and_contact_evidence():
    result = analysis.funnel(database(paid="AB"), MARCH)
    assert "cannot be assessed" in result["warning"] and "Most payers" not in result["warning"]


def test_missing_counts_are_reported_not_guessed():
    assert "could not be calculated" in analysis.funnel_statement({"paid": None})


@pytest.mark.parametrize("seed,size", [(20260101, 3000), (2, 200)])
def test_statement_matches_independent_counts_for_other_seeds(tmp_path, seed, size):
    # seed=2, size=200 is the audit's counterexample, where most March payers WERE reached.
    release, db = tmp_path / "release", tmp_path / "demo.duckdb"
    synthetic.generate_package(release, seed=seed, n_accounts=size)
    data.build_database(release, db)

    def rows(path):
        with (release / path).open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    payers = {r["account_id"] for r in rows("feature/recovery_payment_base_v1.csv")
              if r["payment_status"] == "SUCCESS" and r["event_at"].startswith("2026-03")}
    reached = {r["account_id"] for r in rows("golden/golden_targeting.csv") if r["target_date"].startswith("2026-03")} | \
              {r["account_id"] for r in rows("golden/golden_calls.csv")
               if r["call_status"] == "ANSWERED" and r["event_at"].startswith("2026-03")}
    con = data.connect(db)
    try:
        result = analysis.funnel(con, MARCH)
    finally:
        con.close()
    assert result["paid"] == len(payers)
    assert result["paid_and_targeted_or_contacted"] == len(payers & reached)
    majority_reached = 2 * len(payers & reached) > len(payers)
    assert result["warning"].startswith("Most payers") or result["warning"].startswith("Exactly half")
    assert ("were targeted or had an answered call" in result["warning"]) == majority_reached
    if seed == 2:
        assert majority_reached  # the old fixed sentence was false for this package
