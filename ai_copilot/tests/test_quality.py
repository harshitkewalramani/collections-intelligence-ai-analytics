from test_synthetic import demo, demo_con
import csv
from datetime import datetime
import duckdb
from collections_ai import quality, analysis
from collections_ai.semantic import Period

def test_campaign_window_matches_independent_csv(demo, demo_con):
    def rows(name):
        with (demo["release"] / name).open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    campaigns = {r["campaign_id"]: r for r in rows("golden/dim_campaigns.csv")}
    targeting = rows("golden/golden_targeting.csv")
    outside = sum(not (datetime.fromisoformat(campaigns[r["campaign_id"]]["start_at"]).date()
                       <= datetime.fromisoformat(r["target_date"]).date()
                       <= datetime.fromisoformat(campaigns[r["campaign_id"]]["end_at"]).date()) for r in targeting)
    got = quality.campaign_window(demo_con)
    assert got["outside"] == outside and got["comparable"] == len(targeting)
    rc = analysis.root_cause(demo_con, Period.month(2026,2), Period.month(2026,3))
    assert rc["campaign_window"] == got
    assert quality.campaign_window_caption(got) in rc["caveats"]

def test_boundaries_and_unknown_denominator():
    con = duckdb.connect()
    con.execute("CREATE TABLE campaigns(campaign_id VARCHAR,start_at TIMESTAMP,end_at TIMESTAMP)")
    con.execute("INSERT INTO campaigns VALUES ('c','2026-01-01 15:00','2026-01-02 01:00')")
    con.execute("CREATE TABLE targeting(target_id VARCHAR,campaign_id VARCHAR,target_date DATE)")
    con.execute("INSERT INTO targeting VALUES ('1','c','2026-01-01'),('2','c','2026-01-02'),('3','c','2026-01-03'),('4','missing','2026-01-01')")
    got = quality.campaign_window(con)
    assert (got["inside"],got["outside"],got["unknown"],got["comparable"]) == (2,1,1,3)
    con.execute("DELETE FROM targeting")
    assert quality.campaign_window(con)["outside_rate"] is None
    con.close()
