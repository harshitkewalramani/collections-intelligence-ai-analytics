# Test evidence

Every figure here comes from a command that was actually run. Each kind of evidence is kept separate:
- **Deterministic:** rules mode, no LLM.
- **Mocked provider:** unit tests with a fake transport.
- **Live provider:** genuine Gemini calls.
- **Native Neo4j:** a real local server.

## Latest run (18 December 2026)

| Check | Command | Result |
|---|---|---|
| Full suite, default mode | `LLM_PROVIDER= pytest ai_copilot/tests -q` | **326 passed, 8 skipped, 0 failed** (about 77 s). The 2 new tests cover the provider request counter, which counts retries and stops on a daily-quota 429. The 8 skips are the opt-in native Neo4j tests. |
| Live Gemini | `live_smoke.py --demo 1 --demo 3 --demo 5`, then `--demo 1 --demo 3` | 1 genuine pass (demo 5, abstention) and 3 fallbacks; the second run stopped on the daily free-tier 429. See [INTEGRATION_SETUP.md](INTEGRATION_SETUP.md#live-gemini-attempts-18-december-2026-executed-free-tier-no-billing-activated). |

## Previous run (17 December 2026)

| Check | Command | Result |
|---|---|---|
| Full suite, default mode | `pytest ai_copilot/tests -q -rs` | **324 passed, 8 skipped, 0 failed** (about 65 s). All 8 skips are the opt-in native Neo4j tests. The same result holds in a fresh clone of the published tree after generating the data. |
| Full suite, native Neo4j enabled | the same, with `COLLECTIONS_NATIVE_NEO4J_TEST=1` and the dedicated server on 127.0.0.1:17687 | **332 passed, 0 skipped, 0 failed** in 3 of 4 consecutive runs. One run reported a single failure that was not captured and did not reproduce in the next three runs; treat the native suite as possibly flaky. |
| Neo4j full sync | `scripts/neo4j_sync.py --load` | Counts match NetworkX: 7,747 nodes, 28,642 relationships |
| Metric oracle | `test_benchmark.py::test_oracle_matches_all_metric_months` | 14 metrics × Jan–Aug 2026 = **112/112** match (relative tolerance 1e-12; August is a partial month) |
| Rules-mode evaluation | `run_eval.py --system rules` (printed, not saved) | Benchmark 60/60, challenge 24/24, unchanged after removing the README from the RAG corpus |
| Reproducibility | two fresh `synthetic.generate_package` runs, seed 20260101 | 19/19 files byte-identical to each other and to the shipped demo package. All 15 files in `docs/synthetic_sample/` match the generator output. |
| SQL templates | `sqlcheck.check_templates` on a fresh package | 16 templates: 14 executed, 2 explicitly unsupported, 0 failed |
| Graph | `graph.build_graph` | 7,747 nodes, 28,642 edges, 0 ontology errors; 3,000 accounts and 2,801 payments, equal to the SQL row counts |
| App | Streamlit AppTest, every page | 7/7 pages render with 0 exceptions and 0 errors. A server on 127.0.0.1:8510 answers its health check. |

Tests that touch an LLM use mocked transports. They exercise retries, quota errors, malformed tool calls and usage accounting, and they never count as live results.

## Earlier runs (16 December 2026)

- **Browser:** Microsoft Edge (Playwright, headless, dark colour scheme) loaded all 7 pages with 0 exceptions, 0 console errors and 0 page errors. Record: [`BROWSER_CHECK.json`](BROWSER_CHECK.json).
- **SQL run record:** first five rows and a SHA-256 of all rows for each template: [`SQL_CHECK.json`](SQL_CHECK.json).
- **Integrity record:** schema, manifest hashes, orphan keys and the 112 metric comparisons: [`INTEGRITY_CHECK.json`](INTEGRITY_CHECK.json).
- **History:** the suite grew from 150 to 242, then 284, 323 and 324 tests as corrections were added. The earlier counts are superseded.

## Not executed

- **Live LLM benchmark:** not run. The live smoke attempts were cut short by free-tier outages and the daily quota; see [INTEGRATION_SETUP.md](INTEGRATION_SETUP.md#live-gemini-attempts-16-december-2026-executed-free-tier-no-billing-activated).

## Commands

```powershell
$env:HF_HUB_OFFLINE = "1"
.venv/Scripts/python.exe -m pytest ai_copilot/tests -q -rs
.venv/Scripts/python.exe ai_copilot/eval/run_eval.py --set benchmark --system rules
.venv/Scripts/python.exe ai_copilot/eval/run_eval.py --set challenge --system rules
```
