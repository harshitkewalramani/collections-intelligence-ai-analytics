import csv
from pathlib import Path
from test_synthetic import demo
from collections_ai.sqlcheck import check_templates

ROOT = Path(__file__).resolve().parents[2]

def test_all_templates_and_independent_expected_results(demo):
    results = check_templates(ROOT / "sql", demo["release"])
    assert len(results) == 16
    assert not [r for r in results if r["status"] == "failed"]
    by_name = {r["file"]: r for r in results}
    assert sum(r["status"] == "unsupported" for r in results) == 2
    def rows(path):
        with (demo["release"] / path).open(newline="",encoding="utf-8") as f:
            return list(csv.DictReader(f))
    inventory = by_name["sql/01_raw_audit/01_inventory.sql"]["rows"]
    assert {r["table_name"]:r["rows"] for r in inventory} == {
        name:len(rows(f"raw_snapshot/{name}.csv")) for name in ["borrowers","agents","calls","payments"]}
    expected = rows("control/reconciliation_log.csv")
    actual = by_name["sql/04_golden/01_golden_reconciliation.sql"]["rows"]
    for row in actual:
        source = next(r for r in expected if r["source_table"] == row["source_table"])
        assert row["raw_to_clean_check"] == (int(source["raw_rows"])-int(source["exact_duplicates_removed"]) == int(source["clean_rows"]))
        assert row["clean_to_golden_check"] == (int(source["clean_rows"])-int(source["quarantined_rows"]) == int(source["golden_active_rows"]))
    references = {}
    for r in rows("feature/recovery_payment_base_v1.csv"):
        references.setdefault(r["payment_reference"],set()).add(r["account_id"])
    expected_reuse = {ref for ref,accounts in references.items() if ref and len(accounts)>1}
    got = by_name["sql/06_forensics/01_payment_reference_reuse.sql"]["rows"]
    assert {r["payment_reference"] for r in got} == expected_reuse
    for name in ["03_disposition_anomalies.sql","04_timestamp_anomalies.sql"]:
        result = next(r for r in results if r["file"].endswith(name))
        assert result["status"] == "unsupported" and result["rows"][0]["limitation"]

def test_reference_reuse_detects_real_cross_account_duplicate(tmp_path):
    sql = tmp_path / "sql";sql.mkdir()
    source = ROOT / "sql/06_forensics/01_payment_reference_reuse.sql"
    (sql / source.name).write_text(source.read_text())
    release = tmp_path / "release"; (release / "feature").mkdir(parents=True)
    (release / "feature/recovery_payment_base_v1.csv").write_text("payment_reference,account_id,amount\nr,a,10\nr,b,20\ns,a,10\n")
    result = check_templates(sql,release)[0]
    assert result["rows"] == [{"payment_reference":"r","rows":2,"accounts":2,"amounts":2}]
