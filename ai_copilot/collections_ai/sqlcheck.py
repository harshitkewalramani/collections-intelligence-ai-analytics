"""Execute trusted project SQL against a locally generated package, reporting unsupported analyses."""
from __future__ import annotations
import re
from pathlib import Path
import duckdb

def check_templates(sql_dir: Path, release: Path) -> list[dict]:
    results = []
    con = duckdb.connect()
    try:
        for file in sorted(sql_dir.rglob("*.sql")):
            # Rewrite release-relative paths in read_csv(...) and read_csv_auto(...); keep any options.
            sql = re.sub(r"(read_csv(?:_auto)?)\('([^']+)'",
                         lambda m: m[1] + "('" + str((release / m[2]).resolve()).replace("'", "''") + "'",
                         file.read_text(encoding="utf-8"))
            try:
                cursor = con.execute(sql)
                columns = [c[0] for c in cursor.description]
                rows = [dict(zip(columns, r)) for r in cursor.fetchall()]
                unsupported = bool(rows and rows[0].get("analysis_status") == "unsupported")
                results.append({"file": file.relative_to(sql_dir.parent).as_posix(),
                                "status": "unsupported" if unsupported else "executed", "rows": rows})
            except duckdb.Error as error:
                results.append({"file": file.relative_to(sql_dir.parent).as_posix(), "status": "failed", "error": str(error)})
    finally:
        con.close()
    return results
