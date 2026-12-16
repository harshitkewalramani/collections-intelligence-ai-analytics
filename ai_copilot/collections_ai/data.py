"""Build the analytical DuckDB from the release package.

Only the columns listed here enter the database. Names, phones, emails, employee codes,
geo-coordinates and payment references are deliberately absent.
"""
from __future__ import annotations

import logging
from pathlib import Path

import duckdb

from . import config

log = logging.getLogger(__name__)

# table -> (source csv relative to the release root, column expressions, source tables)
TABLES: dict[str, tuple[str, str]] = {
    "payments": (
        "feature/recovery_payment_base_v1.csv",
        "payment_id, account_id, borrower_id, CAST(event_at AS TIMESTAMP) AS event_at, "
        "CAST(amount AS DECIMAL(18,2)) AS amount, payment_status, payment_method, provider_id",
    ),
    "accounts": (
        "golden/dim_accounts.csv",
        "account_id, borrower_id, loan_type, CAST(principal_amount AS DECIMAL(18,2)) AS principal_amount, "
        "CAST(outstanding_amount AS DECIMAL(18,2)) AS outstanding_amount, CAST(dpd AS INTEGER) AS dpd, "
        "risk_segment, status, opened_at",
    ),
    "calls": (
        "golden/golden_calls.csv",
        "call_id, account_id, CAST(event_at AS TIMESTAMP) AS event_at, agent_id, campaign_id, direction, "
        "vendor_id, call_status, CAST(duration_sec AS INTEGER) AS duration_sec",
    ),
    "targeting": (
        "golden/golden_targeting.csv",
        "target_id, account_id, campaign_id, CAST(target_date AS DATE) AS target_date, "
        "CAST(priority AS INTEGER) AS priority, recommended_channel, status",
    ),
    "campaigns": (
        "golden/dim_campaigns.csv",
        "campaign_id, campaign_name, channel, strategy_version, CAST(start_at AS TIMESTAMP) AS start_at, "
        "CAST(end_at AS TIMESTAMP) AS end_at",
    ),
    "attribution": (
        "attribution/attribution_results.csv",
        "attribution_version, touch_type, account_id, CAST(touch_timestamp AS TIMESTAMP) AS touch_at, "
        "payment_id, CAST(payment_timestamp AS TIMESTAMP) AS payment_at, "
        "CAST(window_days AS INTEGER) AS window_days, attribution_status",
    ),
    "digital_events": (
        "golden/golden_digital_events.csv",
        "account_id, CAST(event_at AS TIMESTAMP) AS event_at, channel, event_type",
    ),
    "field_visits": (
        "golden/golden_field_visits.csv",
        "visit_id, account_id, CAST(event_at AS TIMESTAMP) AS event_at, agent_id, visit_type, outcome",
    ),
    "promises": (
        "golden/golden_ptp.csv",
        "ptp_id, account_id, CAST(event_at AS TIMESTAMP) AS event_at, agent_id, "
        "CAST(promised_amount AS DECIMAL(18,2)) AS promised_amount, "
        "CAST(promised_date AS DATE) AS promised_date, status, "
        "CAST(ptp_maturity_anomaly_flag AS BOOLEAN) AS maturity_anomaly",
    ),
    "reconciliation": (
        "control/reconciliation_log.csv",
        "source_table, raw_rows, clean_rows, exact_duplicates_removed, quarantined_rows, golden_active_rows",
    ),
}

SENSITIVE_COLUMNS = {"name", "phone", "email", "city", "state", "agent_name", "employee_code",
                     "latitude", "longitude", "payment_reference", "device_id"}


SYNTHETIC_MANIFEST = "SYNTHETIC_DEMO.json"


def synthetic_marker(db_path: Path | None = None) -> Path:
    """Sidecar file that marks a database built from the synthetic demonstration package."""
    db_path = Path(db_path or config.DB_PATH)
    return db_path.with_name(db_path.name + ".synthetic.json")


def is_synthetic(db_path: Path | None = None) -> bool:
    return synthetic_marker(db_path).exists()


def build_database(release_dir: Path | None = None, db_path: Path | None = None) -> dict[str, int]:
    """(Re)create the analytical database and return row counts.

    The dataset is validated first (files, columns, non-empty). A failed build leaves any
    existing database untouched. A package carrying SYNTHETIC_DEMO.json marks the database as synthetic.
    """
    from . import dataset  # local import: dataset imports this module

    release_dir = Path(release_dir or config.RELEASE_DIR)
    db_path = Path(db_path or config.DB_PATH)
    report = dataset.validate(release_dir)
    if not report.ok:
        raise dataset.DatasetError(dataset.describe_failure(report))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    counts: dict[str, int] = {}
    con = duckdb.connect(str(tmp))
    built = False
    try:
        for table, (source, columns) in TABLES.items():
            try:
                con.execute(
                    f"CREATE TABLE {table} AS SELECT {columns} FROM read_csv_auto(?, header=true)",
                    [str(release_dir / source)],
                )
            except duckdb.Error as error:
                raise dataset.DatasetError(
                    f"{source} could not be loaded into table {table} (unexpected values or types): "
                    f"{str(error).splitlines()[0]}") from error
            counts[table] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            log.info("loaded %s: %s rows", table, counts[table])
        built = True
    finally:
        con.close()
        if not built:
            tmp.unlink(missing_ok=True)
            tmp.with_name(tmp.name + ".wal").unlink(missing_ok=True)
    tmp.replace(db_path)
    marker, manifest = synthetic_marker(db_path), release_dir / SYNTHETIC_MANIFEST
    if manifest.exists():
        marker.write_bytes(manifest.read_bytes())
    else:
        marker.unlink(missing_ok=True)
    return counts


def connect(db_path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """Read-only connection with filesystem and network access disabled."""
    db_path = Path(db_path or config.DB_PATH)
    if not db_path.exists():
        raise FileNotFoundError(
            f"{db_path} not found. For the synthetic demo run python ai_copilot/scripts/make_demo_data.py "
            "and set COLLECTIONS_DEMO=1; for your own copy of the schema-compatible package run "
            "python ai_copilot/scripts/setup_data.py (see ai_copilot/README.md).")
    return duckdb.connect(
        str(db_path), read_only=True,
        config={"enable_external_access": False, "autoload_known_extensions": False,
                "autoinstall_known_extensions": False, "memory_limit": "1GB", "threads": 4},
    )
