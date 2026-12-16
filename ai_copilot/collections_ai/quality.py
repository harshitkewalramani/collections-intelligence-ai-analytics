"""Calculated data-quality measures; no fixed dataset findings."""
from __future__ import annotations
import duckdb

DEFINITION = "Inclusive calendar dates: campaign start date <= target_date <= campaign end date; full snapshot."

def campaign_window(con: duckdb.DuckDBPyConnection) -> dict:
    row = con.execute("""WITH classified AS (
        SELECT t.target_id,
          c.campaign_id IS NOT NULL AND c.start_at IS NOT NULL AND c.end_at IS NOT NULL
          AND t.target_date IS NOT NULL AND CAST(c.start_at AS DATE) <= CAST(c.end_at AS DATE) AS comparable,
          t.target_date BETWEEN CAST(c.start_at AS DATE) AND CAST(c.end_at AS DATE) AS inside
        FROM targeting t LEFT JOIN campaigns c USING(campaign_id))
        SELECT COUNT(*), COUNT(*) FILTER(WHERE comparable),
          COUNT(*) FILTER(WHERE comparable AND NOT inside) FROM classified""").fetchone()
    total, comparable, outside = row
    return {"definition": DEFINITION, "total": total, "comparable": comparable,
            "unknown": total - comparable, "outside": outside,
            "inside": comparable - outside, "outside_rate": outside / comparable if comparable else None}

def campaign_window_caption(result: dict) -> str:
    rate = "not calculable" if result["outside_rate"] is None else f"{result['outside_rate']:.2%}"
    return (f"Campaign-window check (full snapshot, inclusive calendar dates): {result['outside']:,} of "
            f"{result['comparable']:,} comparable targeting rows are outside ({rate}); "
            f"{result['unknown']:,} rows have unknown windows. Same-month overlap does not establish campaign effect.")
