"""Synthetic demonstration dataset: generation, independence, correctness and the app running on it.

Runs without the external private data and without network access.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import re
import os
import socket
import subprocess
import sys
import urllib.request
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from conftest import clear_app_caches, GIT_EXECUTABLE
from collections_ai import agent, config, data, dataset, graph, semantic, sqlsafe, synthetic
from collections_ai.semantic import Period
from test_dataset import make_package

AI_DIR = Path(__file__).resolve().parents[1]
APP = str(AI_DIR / "app.py")
PAGES = ["Executive overview", "Ask your data", "Knowledge graph", "Root cause analysis",
         "Metric dictionary", "AI evaluation", "Data quality and governance"]
ID_COLUMNS = {"account_id", "borrower_id", "campaign_id", "target_id", "call_id", "agent_id", "vendor_id",
              "payment_id", "provider_id", "visit_id", "ptp_id", "payment_reference", "employee_code"}


def rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


@pytest.fixture()
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


@pytest.fixture(scope="session")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("demo")
    release, db = root / "release", root / "demo.duckdb"
    synthetic.generate_package(release)
    counts = data.build_database(release, db)
    return {"release": release, "db": db, "counts": counts}


@pytest.fixture(scope="session")
def demo_con(demo):
    con = data.connect(demo["db"])
    yield con
    con.close()


@pytest.fixture()
def demo_app(demo, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", demo["db"])
    monkeypatch.setattr(config, "RELEASE_DIR", demo["release"])
    monkeypatch.setenv("LLM_PROVIDER", "")
    clear_app_caches()
    yield
    clear_app_caches()


# ------------------------------------------------------------------ generation
def test_generation_is_reproducible(tmp_path):
    a = synthetic.generate_package(tmp_path / "a", seed=11, n_accounts=300)
    b = synthetic.generate_package(tmp_path / "b", seed=11, n_accounts=300)
    c = synthetic.generate_package(tmp_path / "c", seed=12, n_accounts=300)
    assert a["files"] == b["files"]
    assert a["files"] != c["files"]


def test_generation_is_offline_and_independent_of_assignment_data(tmp_path, monkeypatch, no_network):
    monkeypatch.setattr(config, "RELEASE_DIR", tmp_path / "no-such-release")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "no-such-data")
    manifest = synthetic.generate_package(tmp_path / "pkg", n_accounts=300)
    assert manifest["synthetic"] is True
    source = (AI_DIR / "collections_ai" / "synthetic.py").read_text(encoding="utf-8")
    for token in ("RELEASE_DIR", "read_csv", "DictReader", "urlopen", "requests", "import config"):
        assert token not in source


def test_package_passes_pipeline_validation(demo):
    report = dataset.validate(demo["release"])
    assert report.ok, report.problems()
    assert not report.optional_missing


def test_identifiers_and_contact_fields_are_unmistakably_synthetic(demo):
    for path in sorted(demo["release"].rglob("*.csv")):
        for row in rows(path):
            for column, value in row.items():
                if column in ID_COLUMNS and value:
                    # hyphen after the kind: SYN-ACC-000001 cannot contain an ACC0000001-style identifier
                    assert re.fullmatch(r"SYN-[A-Z]+-\d+", value), (path.name, column, value)
                if column == "email":
                    assert value.endswith("@example.invalid")
                if column == "phone":
                    assert value.startswith("+00-0000-")
                if column in ("name", "agent_name"):
                    assert value.startswith("Demo ")


def test_package_carries_disclaimer(demo):
    manifest = json.loads((demo["release"] / synthetic.MANIFEST).read_text(encoding="utf-8"))
    assert manifest["disclaimer"] == synthetic.DISCLAIMER
    for doc in ("golden_docs/README.md", "dq_report/Data_Quality_Report.md", "docs/FINAL_README.md"):
        assert synthetic.DISCLAIMER in (demo["release"] / doc).read_text(encoding="utf-8")


def test_refuses_to_write_into_a_folder_that_is_not_a_demo_package(tmp_path):
    other = tmp_path / "release"
    make_package(other)
    with pytest.raises(FileExistsError):
        synthetic.generate_package(other, n_accounts=300)
    assert not (other / synthetic.MANIFEST).exists()


# ------------------------------------------------------------------ database
def test_database_is_marked_synthetic_and_marker_cleared_on_rebuild(demo, tmp_path):
    assert data.is_synthetic(demo["db"])
    db = tmp_path / "x.duckdb"
    data.build_database(demo["release"], db)
    assert data.is_synthetic(db)
    real_like = tmp_path / "pkg"
    make_package(real_like)
    data.build_database(real_like, db)
    assert not data.is_synthetic(db)


def test_no_sensitive_columns_in_demo_database(demo_con):
    columns = {r[0] for r in demo_con.execute("SELECT column_name FROM information_schema.columns").fetchall()}
    assert not columns & data.SENSITIVE_COLUMNS


def test_row_counts_match_package(demo):
    for table, (source, _) in data.TABLES.items():
        assert demo["counts"][table] == len(rows(demo["release"] / source)), table


def test_every_metric_has_values_for_every_complete_month(demo_con):
    reg = semantic.registry()
    for metric_id in reg.metrics:
        for month in range(1, 8):
            assert reg.value(demo_con, metric_id, Period.month(2026, month)) is not None, (metric_id, month)


def test_gross_recovery_matches_independent_csv_arithmetic(demo, demo_con):
    reg = semantic.registry()
    for month in (2, 3, 7):
        expected = sum(Decimal(r["amount"]) for r in rows(demo["release"] / "feature/recovery_payment_base_v1.csv")
                       if r["payment_status"] == "SUCCESS" and r["event_at"].startswith(f"2026-{month:02d}"))
        assert Decimal(str(reg.value(demo_con, "gross_recovery", Period.month(2026, month)))) == expected


def test_targeted_accounts_matches_independent_csv_count(demo, demo_con):
    expected = len({r["account_id"] for r in rows(demo["release"] / "golden/golden_targeting.csv")
                    if r["target_date"].startswith("2026-03")})
    assert semantic.registry().value(demo_con, "targeted_accounts", Period.month(2026, 3)) == expected


def test_metric_invariants_hold(demo_con):
    reg = semantic.registry()
    for month in range(1, 8):
        p = Period.month(2026, month)
        assert reg.value(demo_con, "attributed_recovery", p) <= reg.value(demo_con, "gross_recovery", p)
        for metric_id in ("payment_conversion", "contact_rate", "payment_success_rate"):
            assert 0 <= reg.value(demo_con, metric_id, p) <= 1
        record = reg.calculate(demo_con, "recovery_per_payer", p).records()[0]
        assert float(record["numerator"]) == pytest.approx(reg.value(demo_con, "gross_recovery", p))


def test_reconciliation_log_matches_raw_and_golden_files(demo, demo_con):
    log = {r[0]: r[1:] for r in demo_con.execute("SELECT * FROM reconciliation").fetchall()}
    for table, raw_file, golden_file in (("payments", "raw_snapshot/payments.csv", "feature/recovery_payment_base_v1.csv"),
                                         ("calls", "raw_snapshot/calls.csv", "golden/golden_calls.csv")):
        raw = [tuple(r.values()) for r in rows(demo["release"] / raw_file)]
        raw_rows, clean_rows, duplicates, quarantined, golden = log[table]
        assert raw_rows == len(raw) and duplicates == len(raw) - len(set(raw))
        assert clean_rows == raw_rows - duplicates and golden == clean_rows - quarantined
        assert golden == len(rows(demo["release"] / golden_file))
    quarantined = rows(demo["release"] / "quarantine/payments_conflicting_ids.csv")
    golden_ids = {r["payment_id"] for r in rows(demo["release"] / "feature/recovery_payment_base_v1.csv")}
    assert quarantined and all(r["payment_id"] in golden_ids for r in quarantined)


def test_injected_quality_faults_are_detectable(demo_con, demo):
    g = graph.build_graph(demo_con)
    assert graph.validate(g) == []
    assert graph.identifier_conflicts(g)["conflicting_borrower_id"] > 0
    flags = demo_con.execute("SELECT COUNT(*) FROM promises WHERE maturity_anomaly").fetchone()[0]
    assert flags > 0
    outside = demo_con.execute("""SELECT COUNT(*) FROM targeting t JOIN campaigns c USING (campaign_id)
        WHERE t.target_date < CAST(c.start_at AS DATE) OR t.target_date > CAST(c.end_at AS DATE)""").fetchone()[0]
    assert outside > 0


def test_sql_guardrails_on_demo_database(demo_con):
    with pytest.raises(sqlsafe.UnsafeSQLError):
        sqlsafe.validate("DROP TABLE payments")
    assert sqlsafe.execute(demo_con, "SELECT COUNT(*) AS n FROM accounts").records()[0]["n"] == 3000


# ------------------------------------------------------------------ copilot and app
def test_deterministic_copilot_on_demo(demo_con):
    bot = agent.Copilot(None, con=demo_con)
    expected = semantic.registry().value(demo_con, "targeted_accounts", Period.month(2026, 3))
    answer = bot.ask("How many accounts were targeted in March?")
    assert answer.status == "answered" and f"{int(expected):,}" in answer.text
    assert bot.ask("What is our conversion?").status == "clarify"
    assert bot.ask("DROP TABLE payments").status == "refused"
    lookup = bot.ask("Show the graph profile for SYN-ACC-000002")
    assert lookup.status == "answered" and "SYN-ACC-000002" in lookup.text


@pytest.mark.parametrize("page", PAGES)
def test_app_pages_render_on_demo_with_banner(demo_app, page):
    app = AppTest.from_file(APP, default_timeout=180).run()
    app.sidebar.radio[0].set_value(page).run()
    assert not app.exception, app.exception
    assert app.header[0].value
    assert any("Powered by independently generated synthetic demonstration data." == c.value
               for c in app.sidebar.caption)


def test_app_question_and_download_on_demo(demo_app, demo_con):
    expected = semantic.registry().value(demo_con, "targeted_accounts", Period.month(2026, 3))
    app = AppTest.from_file(APP, default_timeout=180).run()
    app.sidebar.radio[0].set_value("Ask your data").run()
    app.text_input[0].input("How many accounts were targeted in March?").run()
    assert f"{int(expected):,}" in app.success[0].value and "FROM targeting" in app.code[0].value
    app.sidebar.radio[0].set_value("Root cause analysis").run()
    assert not app.exception
    assert app.get("download_button"), "insight report download is missing"
    app.selectbox[0].set_value("Jan 2026").run()
    assert not app.exception


def test_make_demo_data_script_offline(tmp_path, no_network, capsys):
    spec = importlib.util.spec_from_file_location("make_demo_data", AI_DIR / "scripts" / "make_demo_data.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    out, db = tmp_path / "release", tmp_path / "demo.duckdb"
    args = ["--out", str(out), "--db", str(db), "--accounts", "300"]
    assert script.main(args) == 0 and data.is_synthetic(db)
    assert script.main(args) == 0  # regenerating a demo package in place is allowed
    other = tmp_path / "assignment"
    make_package(other)
    assert script.main(["--out", str(other), "--no-build"]) == 2
    assert "SYNTHETIC DEMONSTRATION DATA" in capsys.readouterr().out


def test_demo_switch_selects_demo_paths(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COLLECTIONS_")} | {"COLLECTIONS_DEMO": "1"}
    code = "from collections_ai import config; print(config.DB_PATH.name, config.RELEASE_DIR.parent.name)"
    result = subprocess.run([sys.executable, "-c", code], cwd=AI_DIR, env=env, capture_output=True, text=True, check=True)
    assert result.stdout.split() == ["collections_ai_demo.duckdb", "demo"]


@pytest.mark.skipif(GIT_EXECUTABLE is None, reason="Git is not installed")
def test_generated_demo_data_is_git_ignored():
    repo = AI_DIR.parent
    for path in ("data/demo/release/golden/dim_accounts.csv", "data/demo/collections_ai_demo.duckdb",
                 "data/demo/collections_ai_demo.duckdb.synthetic.json"):
        assert subprocess.run([GIT_EXECUTABLE, "check-ignore", "-q", path], cwd=repo).returncode == 0, path


def test_committed_preview_equals_generator_output(demo, tmp_path):
    """docs/synthetic_sample must be exactly what the default seed generates (so it cannot hold other data)."""
    committed = AI_DIR.parent / "docs" / "synthetic_sample"
    fresh = synthetic.write_sample(demo["release"], tmp_path / "sample")
    assert sorted(p.name for p in committed.glob("*.csv")) == sorted(p.name for p in fresh)
    for path in fresh:
        assert (committed / path.name).read_bytes() == path.read_bytes(), path.name


def test_root_cause_narrative_follows_the_data(demo_con):
    """Fixed wording must not assert a flat daily rate when the data say otherwise (found on the demo data)."""
    from collections_ai import analysis

    for a, b in ((2, 3), (3, 4), (6, 7), (1, 2)):
        rc = analysis.root_cause(demo_con, Period.month(2026, a), Period.month(2026, b))
        per_day = rc["values"]["gross_recovery_per_day"]["pct_change"]
        text = " ".join(f["text"] for f in rc["findings"])
        if "nearly flat" in text:
            assert abs(per_day) <= 0.02
    answer = agent.Copilot(None, con=demo_con).ask("Should management approve the proposed rollout?")
    assert "only -" not in answer.text


def test_synthetic_identifiers_names_and_emails_are_redacted_before_external_calls(demo, monkeypatch):
    from collections_ai import privacy

    monkeypatch.setattr(config, "RELEASE_DIR", demo["release"])
    privacy._private_names.cache_clear()
    try:
        alias = privacy.Pseudonymiser()
        hidden = alias.hide("SYN-ACC-000012 paid; contact Demo Borrower 00012 at borrower00012@example.invalid")
        assert "SYN-ACC-000012" not in hidden and "Demo Borrower" not in hidden and "example.invalid" not in hidden
        assert "SYN-ACC-000012" in alias.restore(hidden)
    finally:
        privacy._private_names.cache_clear()
