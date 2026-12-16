import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest
from test_synthetic import demo, demo_con
from collections_ai import semantic
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from eval.ground_truth import Oracle, METRICS
from eval.run_eval import check, QUESTIONS

def test_oracle_matches_all_metric_months(demo,demo_con):
    oracle=Oracle(demo["release"])
    for month in range(1,9):  # Jan-Aug; August is a partial month
        values=oracle.values(f"2026-{month:02d}")
        for metric in METRICS:
            assert values[metric] == pytest.approx(semantic.registry().value(demo_con,metric,semantic.Period.month(2026,month)),rel=1e-12)

def test_splits_cover_metrics_and_do_not_duplicate_questions():
    splits=json.loads(QUESTIONS.read_text())["splits"]
    assert not ({c["q"] for c in splits['dev']} & {c["q"] for c in splits['held_out']})
    for cases in splits.values():
        assert {c['expect']['metric'] for c in cases if c['kind']=='metric'}==set(METRICS)
    source=Path(__file__).resolve().parents[1]/'eval/ground_truth.py'
    assert 'from collections_ai' not in source.read_text() and 'import duckdb' not in source.read_text()

def test_scorer_rejects_wrong_result_and_status():
    answer=SimpleNamespace(status='answered',text='9 accounts',data=[{'value':9}],evidence=[],citations=[],sql=[])
    checks=check({'kind':'metric','status':'answered'},answer,[{'value':10,'type':'count'}])
    assert not checks['result_correctness'] and not checks['answer_numeric_accuracy'] and not checks['citation_source_valid']  # renamed from citation_grounding in criteria v3
    assert not check({'kind':'unanswerable','status':'abstain'},answer,[])['status']


def test_citation_sections_and_percentage_points_are_supported():
    from eval.run_eval import valid_citation, numbers
    assert valid_citation('metrics.yaml:gross_recovery ' + chr(167) + ' Metric: Gross recovery',[])
    assert not valid_citation('metrics.yaml:invented',[])
    # Criteria version 3 keeps percentage points as their own unit instead of folding them into '%'.
    assert numbers('+2.51 percentage points')[0][0:2] == (2.51,'pp')

def test_derived_per_day_evidence_is_independent(demo,demo_con):
    from collections_ai import analysis
    oracle=Oracle(demo['release'])
    before,after = oracle.values('2026-02')['calls_made'],oracle.values('2026-03')['calls_made']
    got=analysis.compare(demo_con,'calls_made',semantic.Period.month(2026,2),semantic.Period.month(2026,3))
    assert got['per_calendar_day_pct_change'] == pytest.approx((after/31)/(before/28)-1)


def test_wrong_currency_is_not_numeric_correctness():
    answer=SimpleNamespace(status='answered',text='$10',data=[{'value':10}],evidence=[],citations=['executed SQL result'],sql=['SELECT SUM(amount) FROM payments'])
    assert not check({'kind':'metric','status':'answered'},answer,[{'value':10,'type':'money'}])['currency_units']
