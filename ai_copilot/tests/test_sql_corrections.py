"""Regression tests for the corrected payment-multiplicity, channel-conversion and DPD templates (audit F01-F04).

Expected values are calculated here from the CSV files with plain Python (csv, Decimal, datetime), not
from the SQL under test.
"""
from __future__ import annotations

import csv
import shutil
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from collections_ai.sqlcheck import check_templates
from test_synthetic import demo  # noqa: F401  (session fixture)

ROOT = Path(__file__).resolve().parents[2]
DEDUP = "sql/03_clean/01_payment_dedup.sql"
CHANNEL = "sql/05_metrics/04_channel_conversion_v2.sql"
DPD = "sql/07_driver_analysis/02_dpd_decomposition.sql"
SNAPSHOT_END = datetime(2026, 8, 9)
WINDOW = timedelta(days=7)


def _rows(release: Path, path: str) -> list[dict]:
    with (release / path).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _run(release: Path, template: str, tmp_path: Path) -> list[dict]:
    """Run one template on its own so a fixture package needs only the files that template reads."""
    sql = tmp_path / "sql"
    sql.mkdir(exist_ok=True)
    shutil.copy(ROOT / template, sql / Path(template).name)
    result = check_templates(sql, release)[0]
    assert result["status"] == "executed", result
    return result["rows"]


def _write(release: Path, path: str, header: list[str], rows: list[list]) -> None:
    target = release / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


# ------------------------------------------------------------------ F01
def _independent_multiplicity(raw: list[dict]) -> tuple[int, int, int, int]:
    by_id: dict[str, list[tuple]] = defaultdict(list)
    for row in raw:
        by_id[row["payment_id"]].append(tuple(row.values()))
    repeated = {k: v for k, v in by_id.items() if len(v) > 1}
    exact = sum(len(v) - len(set(v)) for v in repeated.values())
    conflicting = sum(len(set(v)) - 1 for v in repeated.values())
    both = sum(1 for v in repeated.values() if len(v) > len(set(v)) and len(set(v)) > 1)
    return len(repeated), exact, conflicting, both


def test_dedup_separates_exact_duplicates_from_conflicting_versions(demo, tmp_path):  # noqa: F811
    raw = _rows(demo["release"], "raw_snapshot/payments.csv")
    groups, exact, conflicting, both = _independent_multiplicity(raw)
    assert (groups, exact, conflicting, both) == (35, 28, 8, 1)  # default seed, verified independently
    got = _run(demo["release"], DEDUP, tmp_path)
    assert len(got) == groups
    assert sum(r["exact_duplicate_excess_rows"] for r in got) == exact
    assert sum(r["conflicting_version_excess_rows"] for r in got) == conflicting
    assert sum(r["multiplicity_type"] == "EXACT_DUPLICATE_AND_CONFLICTING_VERSIONS" for r in got) == both
    # The generator's own accounting agrees.
    log = next(r for r in _rows(demo["release"], "control/reconciliation_log.csv") if r["source_table"] == "payments")
    assert int(log["exact_duplicates_removed"]) == exact
    assert int(log["quarantined_rows"]) == conflicting
    # No conflicting version is silently resolved: every one is routed to review.
    assert all(r["resolution"] == "QUARANTINE_FOR_REVIEW" for r in got if r["distinct_versions"] > 1)
    assert all(r["resolution"] == "COLLAPSE_TO_ONE_ROW" for r in got if r["distinct_versions"] == 1)


def test_dedup_controlled_fixture(tmp_path):
    header = ["payment_id", "account_id", "borrower_id", "event_at", "amount", "payment_status",
              "payment_method", "provider_id", "payment_reference"]
    base = ["P1", "A1", "B1", "2026-03-01 10:00:00", "100.00", "SUCCESS", "UPI", "V1", "R1"]
    rows = [base, base,                                  # exact duplicate only
            ["P2", *base[1:4], "200.00", *base[5:]], ["P2", *base[1:4], "250.00", *base[5:]],  # conflict only
            ["P3", *base[1:]], ["P3", *base[1:]], ["P3", *base[1:4], "100.0", *base[5:]],      # both; 100.0 differs as text
            ["P4", *base[1:]]]                           # unique
    release = tmp_path / "release"
    _write(release, "raw_snapshot/payments.csv", header, rows)
    got = {r["payment_id"]: r for r in _run(release, DEDUP, tmp_path)}
    assert set(got) == {"P1", "P2", "P3"}
    assert (got["P1"]["exact_duplicate_excess_rows"], got["P1"]["conflicting_version_excess_rows"]) == (1, 0)
    assert (got["P2"]["exact_duplicate_excess_rows"], got["P2"]["conflicting_version_excess_rows"]) == (0, 1)
    assert (got["P3"]["exact_duplicate_excess_rows"], got["P3"]["conflicting_version_excess_rows"]) == (1, 1)
    assert got["P1"]["multiplicity_type"] == "EXACT_DUPLICATE"
    assert got["P2"]["multiplicity_type"] == "CONFLICTING_VERSIONS"
    assert got["P3"]["multiplicity_type"] == "EXACT_DUPLICATE_AND_CONFLICTING_VERSIONS"


# ------------------------------------------------------------------ F02
def _independent_channel_rates(release: Path) -> dict[str, dict]:
    touches: list[tuple[str, str, datetime]] = []
    for r in _rows(release, "golden/golden_calls.csv"):
        touches.append((r["account_id"], "CALL", datetime.fromisoformat(r["event_at"])))
    for r in _rows(release, "golden/golden_digital_events.csv"):
        if r["event_type"] in ("DELIVERED", "READ", "CLICKED"):
            touches.append((r["account_id"], r["channel"], datetime.fromisoformat(r["event_at"])))
    for r in _rows(release, "golden/golden_field_visits.csv"):
        touches.append((r["account_id"], "FIELD", datetime.fromisoformat(r["event_at"])))
    touches = [t for t in touches if t[2] <= SNAPSHOT_END - WINDOW]
    paid: dict[str, list[datetime]] = defaultdict(list)
    for r in _rows(release, "feature/recovery_payment_base_v1.csv"):
        if r["payment_status"] == "SUCCESS":
            paid[r["account_id"]].append(datetime.fromisoformat(r["event_at"]))
    touched: dict[str, set] = defaultdict(set)
    converted: dict[str, set] = defaultdict(set)
    for account, channel, at in touches:
        touched[channel].add(account)
        if any(at <= p <= at + WINDOW for p in paid.get(account, [])):
            converted[channel].add(account)
    channels_of: dict[str, set] = defaultdict(set)
    for channel, accounts in touched.items():
        for a in accounts:
            channels_of[a].add(channel)
    return {c: {"touched_accounts": len(a), "converted_accounts": len(converted[c]),
                "multi_channel_accounts": sum(len(channels_of[x]) > 1 for x in a)} for c, a in touched.items()}


def test_channel_conversion_uses_touched_population(demo, tmp_path):  # noqa: F811
    expected = _independent_channel_rates(demo["release"])
    got = {r["channel"]: r for r in _run(demo["release"], CHANNEL, tmp_path)}
    assert set(got) == set(expected) == {"CALL", "SMS", "WHATSAPP", "FIELD"}
    for channel, exp in expected.items():
        row = got[channel]
        assert row["touched_accounts"] == exp["touched_accounts"]
        assert row["converted_accounts"] == exp["converted_accounts"]
        assert row["multi_channel_accounts"] == exp["multi_channel_accounts"]
        assert row["touched_without_payment"] == exp["touched_accounts"] - exp["converted_accounts"]
        assert row["conversion_rate"] == pytest.approx(exp["converted_accounts"] / exp["touched_accounts"])
        # The audit's defect: payment-conditioned rows produced 100%. Non-payers must now be in the denominator.
        assert row["touched_without_payment"] > 0 and row["conversion_rate"] < 1


def test_channel_conversion_controlled_fixture(tmp_path):
    release = tmp_path / "release"
    _write(release, "golden/golden_calls.csv", ["call_id", "account_id", "event_at", "call_status"], [
        ["C1", "A1", "2026-03-01 10:00:00", "ANSWERED"],   # A1 pays 3 days later: converted
        ["C2", "A2", "2026-03-01 10:00:00", "FAILED"],     # A2 never pays: denominator only
        ["C3", "A3", "2026-03-01 10:00:00", "ANSWERED"],   # A3 pays 8 days later: outside window
        ["C4", "A4", "2026-03-01 10:00:00", "ANSWERED"],   # A4 payment FAILED: not converted
        ["C5", "A5", "2026-08-05 10:00:00", "ANSWERED"],   # within the last 7 days: not eligible
    ])
    _write(release, "golden/golden_digital_events.csv", ["account_id", "event_at", "channel", "event_type"], [
        ["A1", "2026-03-02 09:00:00", "SMS", "DELIVERED"],  # A1 also on SMS: multi-channel, counts in both
        ["A2", "2026-03-02 09:00:00", "SMS", "SENT"],       # SENT is not a touch
    ])
    _write(release, "golden/golden_field_visits.csv", ["visit_id", "account_id", "event_at"], [])
    _write(release, "feature/recovery_payment_base_v1.csv", ["payment_id", "account_id", "event_at", "payment_status"], [
        ["P1", "A1", "2026-03-04 10:00:00", "SUCCESS"],
        ["P3", "A3", "2026-03-09 10:00:01", "SUCCESS"],
        ["P4", "A4", "2026-03-02 10:00:00", "FAILED"],
        ["P5", "A5", "2026-08-06 10:00:00", "SUCCESS"],
    ])
    got = {r["channel"]: r for r in _run(release, CHANNEL, tmp_path)}
    assert set(got) == {"CALL", "SMS"}
    assert (got["CALL"]["touched_accounts"], got["CALL"]["converted_accounts"]) == (4, 1)
    assert got["CALL"]["conversion_rate"] == pytest.approx(0.25)
    assert got["CALL"]["multi_channel_accounts"] == 1
    assert (got["SMS"]["touched_accounts"], got["SMS"]["converted_accounts"]) == (1, 1)


# ------------------------------------------------------------------ F03
def _bucket(dpd: int) -> str:
    if dpd <= 0:
        return "dpd<=0"
    for upper, name in ((30, "1-30"), (60, "31-60"), (90, "61-90"), (120, "91-120")):
        if dpd <= upper:
            return name
    return "120+"


def test_dpd_decomposition_is_calculated_and_explains_offsetting(demo, tmp_path):  # noqa: F811
    release = demo["release"]
    dpd = {r["account_id"]: int(r["dpd"]) for r in _rows(release, "golden/dim_accounts.csv")}
    sums: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for r in _rows(release, "feature/recovery_payment_base_v1.csv"):
        month = r["event_at"][:7]
        if r["payment_status"] == "SUCCESS" and month in ("2026-02", "2026-03"):
            sums[(month, _bucket(dpd[r["account_id"]]))] += Decimal(r["amount"])
    buckets = {b for _, b in sums}
    change = {b: sums[("2026-03", b)] - sums[("2026-02", b)] for b in buckets}
    net = sum(change.values())
    gross = sum(abs(v) for v in change.values())

    got = {r["dpd_bucket"]: r for r in _run(release, DPD, tmp_path)}
    assert set(got) == buckets and "0-30" not in got
    for b in buckets:
        assert got[b]["change"] == change[b]
        assert got[b]["share_of_net_change"] == pytest.approx(float(change[b] / net))
        assert got[b]["share_of_gross_movement"] == pytest.approx(float(abs(change[b]) / gross))
        expected_direction = "OFFSETTING" if (change[b] > 0) != (net > 0) and change[b] != 0 else "SAME_DIRECTION"
        assert got[b]["direction_vs_net"] == expected_direction
    assert sum(r["change"] for r in got.values()) == got["1-30"]["net_change"] == net
    assert sum(r["share_of_gross_movement"] for r in got.values()) == pytest.approx(1.0)
    # The audit's figure, recomputed: about -334% of the net change, because the 1-30 bucket moved against
    # a small net increase. It is a correct signed ratio but not a meaningful "share of growth".
    assert float(change["1-30"] / net) == pytest.approx(-3.340153169546, rel=1e-9)
    assert got["1-30"]["direction_vs_net"] == "OFFSETTING"


def test_no_fixed_headline_shares_remain_in_sql():
    text = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "sql").rglob("*.sql"))
    assert "71.5" not in text
    assert "locked" not in text.lower()
    assert "source_system + source_record_id" not in text


def test_staging_flags_cast_failures_without_dropping_rows(tmp_path):
    release = tmp_path / "release"
    header = ["payment_id", "account_id", "borrower_id", "event_at", "amount", "payment_status",
              "payment_method", "provider_id", "payment_reference"]
    _write(release, "raw_snapshot/payments.csv", header, [
        ["P1", "A1", "B1", "2026-03-01 10:00:00", "100.00", "SUCCESS", "UPI", "V1", "R1"],
        ["P2", "A1", "B1", "not a time", "abc", "SUCCESS", "UPI", "V1", "R2"],
        ["P3", "A1", "B1", "", "", "SUCCESS", "UPI", "V1", "R3"],
    ])
    got = {r["payment_id"]: r for r in _run(release, "sql/02_staging/01_cast_and_contracts.sql", tmp_path)}
    assert len(got) == 3
    assert not got["P1"]["event_at_cast_failed"] and not got["P1"]["amount_cast_failed"]
    assert got["P2"]["event_at_cast_failed"] and got["P2"]["amount_cast_failed"]
    assert not got["P3"]["event_at_cast_failed"] and not got["P3"]["amount_cast_failed"]  # missing, not malformed
