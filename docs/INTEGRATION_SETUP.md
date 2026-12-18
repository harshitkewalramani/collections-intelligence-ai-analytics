# Integration setup: native Neo4j and a live LLM

**Status as of 18 December 2026:**
- **Native Neo4j: installed and verified.** A dedicated Neo4j Community 5.26.35 instance was installed with the owner's approval, using Option A below. It runs on 127.0.0.1:17687 (Bolt) and 127.0.0.1:17474 (HTTP), with a Temurin JRE 21, inside the ignored `.cache/neo4j`, with new random credentials in the ignored `.local/neo4j_runtime.json`. The other Neo4j instance on 7474/7687 was not touched.
  - With native tests enabled, the full suite gave **292 passed, 0 skipped, 0 failed**.
  - `neo4j_sync.py --load` loaded the full synthetic graph (7,747 nodes, 28,642 relationships). The counts match NetworkX on the first load and again on a repeated load.
  - The Knowledge graph page's "Check local Neo4j" panel reported matching counts in Edge.
  - The native tests delete the `CollectionsEntity` namespace when they finish. Re-run `neo4j_sync.py --load` afterwards.
- **Live LLM: partly verified, no live accuracy measured.** Five free-tier Gemini smoke runs were made on 16 and 18 December 2026, with no billing. They produced 4 genuine model responses out of 15 demonstrations; the rest hit HTTP 503, read timeouts or the daily 429. Demos 2 (RAG), 4 (tool calling and Neo4j lineage) and 5 (abstention) passed with genuine Gemini answers. Demo 3 (Text-to-SQL) produced correct Gemini SQL, but no grounded Gemini explanation has been observed yet. Demo 1 (root cause) has not produced a Gemini answer. See [Live Gemini attempts](#live-gemini-attempts-16-december-2026-executed-free-tier-no-billing-activated) and [18 December](#live-gemini-attempts-18-december-2026-executed-free-tier-no-billing-activated) below. The raw results are published in [`evidence/live_gemini/`](evidence/live_gemini/).

## 1. Dedicated Neo4j test server (ports 17687 and 17474)

Use a server that is separate from every other project:
- **Do not** reuse another project's Neo4j instance, data directory or credentials.
- On the development machine, another Neo4j process was found listening on 7474/7687. Leave it alone.
- The native tests refuse any URI that is not on port 17687.

### Option A: the portable script (downloads Neo4j Community 5.26 and a Java runtime)

The script installs Neo4j Community 5.26.35 (GPLv3) and a Temurin JRE into the ignored `.cache/neo4j`. Run it only after the owner approves that download.

```powershell
# 1. Confirm the ports are free (no output means free).
netstat -ano | findstr ":17687 :17474"
# 2. Install, set a random password, start on 127.0.0.1:17687 / :17474.
.venv\Scripts\python.exe ai_copilot\scripts\local_neo4j.py
```

What the script does:
- It writes the generated credentials to the ignored file `.local/neo4j_runtime.json`. Nothing is copied from another project.
- It binds the server to 127.0.0.1 only.

### Option B: any other Neo4j 5.x you control

Configure `server.bolt.listen_address=127.0.0.1:17687` and `server.http.listen_address=127.0.0.1:17474`, and set a new password for this project only.

### Run the native tests

The native tests own the `CollectionsEntity`, `IsolationProbe` and `ForeignTestEntity` labels in the test database, and they delete them at the end. Point them only at the dedicated test server.

```powershell
$env:COLLECTIONS_NATIVE_NEO4J_TEST = "1"
$env:COLLECTIONS_TEST_NEO4J_URI = "bolt://127.0.0.1:17687"
$env:COLLECTIONS_TEST_NEO4J_USER = "neo4j"
$env:COLLECTIONS_TEST_NEO4J_PASSWORD = "<password from .local/neo4j_runtime.json>"
$env:COLLECTIONS_TEST_NEO4J_DATABASE = "neo4j"
.venv\Scripts\python.exe -m pytest ai_copilot/tests/test_neo4j_native.py ai_copilot/tests/test_neo4j_snapshot.py -v -rs
```

| Native test | What it checks |
|---|---|
| `test_native_connection` | Bolt connectivity |
| `test_native_initial_and_repeated_import` | The first import and an identical second import give the same counts as NetworkX |
| `test_native_snapshot_replacement_removes_obsolete_relationships_and_nodes` | A smaller snapshot deletes obsolete relationships and nodes |
| `test_native_rollback_keeps_previous_snapshot` | A foreign relationship blocks the delete; the whole transaction rolls back; the previous snapshot is intact |
| `test_native_namespace_isolation` | Nodes outside `CollectionsEntity` survive a replacement import |
| `test_native_named_queries_return_expected_values` | `metric_lineage`, `campaign_accounts` and `account_payments` return hand-computed values |
| `test_native_repeat_and_snapshot_replacement` (existing) | Repeat and replacement on the original fixture |

### Sync the full synthetic graph

```powershell
.venv\Scripts\python.exe ai_copilot\scripts\neo4j_sync.py --load
```

The command reads `.local/neo4j_runtime.json`, or `NEO4J_URI`, `NEO4J_USER` and `NEO4J_PASSWORD`. It then compares Neo4j counts with NetworkX counts.

Record a pass in `docs/TESTING.md` only after these commands have actually been run and have passed.

## 2. Live LLM (Gemini free tier, through its OpenAI-compatible endpoint)

**Data and cost safeguards:**
- Only synthetic, aggregated tool results are sent. Row identifiers are redacted before any call.
- Do not enable billing. Do not copy keys from another project.

**Checked against Google's official documentation on 16 December 2026.** The `ai.google.dev/gemini-api/docs` pages now redirect to `aistudio.google.com/docs`.
- **OpenAI-compatible endpoint:** `https://generativelanguage.googleapis.com/v1beta/openai/` with `Authorization: Bearer <key>`. Function calling through `/chat/completions` is supported. Google still describes the OpenAI-library support as beta. This is the endpoint the code already uses.
- **Free tier text models** (input and output "Free of charge"): `gemini-3.5-flash-lite`, `gemini-3.6-flash` and `gemini-3.8-flash`, all labelled Stable, plus `gemini-4-hydrogen`. `gemini-4-carbon` and `gemini-4-neon` are not on the free tier.
  - Recommended: `LLM_MODEL=gemini-3.5-flash-lite`. It is stable, free and the lightest model, which suits the request pacing. Its free-tier limits are not on the documentation page, so check them in AI Studio.
  - Alternative: `gemini-3.8-flash`, which is stronger.
- **Free-tier terms:**
  - Content sent on the free tier is used to improve Google's products. This project sends only synthetic, aggregated tool results.
  - Reasoning cannot be switched off on Gemini 3/4 models.
  - Limits apply per project and reset at midnight Pacific time. The documentation page does not list text-model RPM/RPD; check the live limits at https://aistudio.google.com/rate-limit.
- **What makes a project paid:** a project moves to paid Tier 1 when billing is set up. On postpay that means linking a billing account; on prepay it means adding at least $5. Do neither.

1. **Create a key.** Use https://aistudio.google.com/apikey, in a new project used only for this repository.
   - Do not attach a billing account. If AI Studio offers to set up billing or upgrade, decline.
   - Confirm that the project's tier shows as **Free**.
   - New keys are created as auth keys and can take about a minute to work, so retry once after a 401.
   - Do not reuse the original project's key.
2. **Put the credentials in the ignored `.env`** at the repository root. Never put them in `.env.example`.
   ```
   LLM_PROVIDER=gemini
   GEMINI_API_KEY=<your key>
   LLM_MODEL=gemini-3.5-flash-lite
   LLM_REQUEST_INTERVAL_SECONDS=6
   LLM_TIMEOUT_SECONDS=60
   LLM_MAX_RETRIES=2
   ```
   - `LLM_MODEL` has no default. The code refuses to start without it.
   - Token costs are reported only if you set `LLM_PRICE_IN` and `LLM_PRICE_OUT` (per million tokens). Otherwise they stay unknown.
3. **Run the smoke test.** It runs five demonstrations and writes the output to the ignored `ai_copilot/build/`:
   ```powershell
   .venv\Scripts\python.exe ai_copilot\scripts\live_smoke.py
   ```
   A demonstration that fell back to rules mode is reported as a fallback, not as a live success.
4. **Run the benchmarks.** Each saved run is a new timestamped file; no earlier result is overwritten.
   ```powershell
   .venv\Scripts\python.exe ai_copilot\eval\run_eval.py --system llm --set benchmark --save
   .venv\Scripts\python.exe ai_copilot\eval\run_eval.py --system llm --set challenge --save
   ```
   Report live accuracy only from these saved files. No live LLM accuracy has been measured so far.

   Each record carries a `response_source`:
   - `provider`: a genuine model answer
   - `local_guard`: a deterministic safety, causal or ambiguity guard
   - `deterministic_fallback`: the provider failed and rules mode answered instead

   The summary counts each source. Only `provider` records count as live results.

**What the live path covers once configured:**
- tool calling: metric, comparison, root-cause, SQL, graph, Cypher, document search and channel-association tools
- Text-to-SQL through `run_sql`, behind the SQL safety validator
- grounded document search (RAG) with citations
- business analysis (root cause and rollout recommendation)
- refusals, ambiguity and causal guards, which are deterministic and run before any model call
- fallback when the provider fails, labelled as fallback

Without a key, `live_smoke.py` and `run_eval.py --system llm` stop with "LIVE EXECUTION BLOCKED" / "Live evaluation blocked" and make no call (checked 16 Dec 2026).

Anthropic is also supported (`LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY`). It is a paid API and needs separate approval before use.

## Live Gemini attempts, 16 December 2026 (executed, free tier, no billing activated)

| Attempt | Model | Genuine provider answers | Result file (copy in `docs/evidence/live_gemini/`) |
|---|---|---|---|
| 1 | gemini-3.5-flash-lite | 0/5. Every call returned HTTP 503 UNAVAILABLE ("high demand"); one read timeout | `ai_copilot/build/live_smoke_20261216_215235_206721.json` |
| 2 | gemini-3.6-flash, timeout 120 s, new backoff | 3/5 (demos 2, 3, 4). Demo 1 fell back after repeated 503s; demo 5 after HTTP 429 | `ai_copilot/build/live_smoke_20261216_221750_058581.json` |
| 3 | gemini-3.6-flash, demos 1, 3, 5 only | 0/1. The first request returned HTTP 429 with quota `GenerateRequestsPerDayPerProjectPerModel-FreeTier` (daily free-tier limit). The run stopped at once; demos 3 and 5 were not attempted | `ai_copilot/build/live_smoke_20261216_230620_489954.json` |

What attempt 2 showed:
- Demo 2 (RAG): answered, grounded in metrics.yaml and METHODOLOGY.md, no warnings.
- Demo 3 (Text-to-SQL): the model called the tools and wrote SQL whose rows match the CSV oracle exactly. Its explanation gave a total of 369 payments instead of the true 329. The grounding check flagged it and the answer was withheld (status abstain).
- Demo 4 (graph): lineage answered from the graph and from local Neo4j.

Fallback answers carry an "LLM unavailable" warning and are never counted as provider answers. The live benchmark was not run, because the smoke test did not pass 5/5.

On 17 December 2026 a documentation check sent one unintended request, because the local `.env` still selected Gemini. It returned HTTP 429 (daily free-tier quota) and produced no model answer. It is not counted as a live result. Documentation checks now force rules mode with an empty `LLM_PROVIDER`.

Changes made after attempt 2 (all tested offline):
- Grouped `run_sql` results now include `verified_totals`. These are exact local sums across the returned rows, given only for SUM and COUNT columns (not COUNT DISTINCT, averages or ratios), and omitted when the result is truncated. The system prompt forbids the model from doing its own row arithmetic. The number-grounding check is unchanged.
- A daily-quota 429 is never retried. The provider object refuses any further request, and the eval runner and smoke script stop and keep their partial results (`stopped_early` and `questions_not_run` in the eval summary).

## Live Gemini attempts, 18 December 2026 (executed, free tier, no billing activated)

Only the three unfinished demonstrations were run. Before the run, a metadata request (`GET v1beta/models/gemini-3.6-flash`, which uses no generation quota) confirmed the model was available. The last quota error named a `FreeTier` quota, and Google's pricing page lists Gemini 3.6 Flash input and output as free of charge on the free tier. `live_smoke.py` now records `provider_requests` and `provider_statuses` for each demonstration, counting every HTTP request including retries and failures.

| Attempt | Model | Genuine provider answers | Result file (copy in `docs/evidence/live_gemini/`) |
|---|---|---|---|
| 4 | gemini-3.6-flash, demos 1, 3, 5 | 1/3 (demo 5). Demo 1 fell back after a read timeout and three 503s. Demo 3 fell back after three read timeouts and two 503s | `ai_copilot/build/live_smoke_20261218_142944_486518.json` |
| 5 | gemini-3.6-flash, demos 1, 3 (one bounded retry after the overload errors) | 0/1. Demo 1 fell back after a read timeout and then HTTP 429 with quota `GenerateRequestsPerDayPerProjectPerModel-FreeTier`. The run stopped at once; demo 3 was not attempted | `ai_copilot/build/live_smoke_20261218_144725_437389.json` |

| Demo | Attempt | Result | Requests (statuses) | Tokens in / out (successful calls) | Time |
|---|---|---|---|---|---|
| 5. "What were the minutes of the board meeting last Tuesday?" | 4 | **Pass, genuine Gemini.** Gemini called `search_documents`, which found no passages (`insufficient_evidence`), then submitted an abstention: "I am unable to provide the minutes of the board meeting because board meeting minutes are not included or tracked within the available collections analytics dataset or documentation." No warnings, and no figures were invented | 2 (200, 200) | 6,345 / 68 | 130 s |
| 3. June 2026 successful payments by method | 4 | **Not counted (fallback).** Gemini wrote valid read-only SQL: `SELECT payment_method, COUNT(*) …, SUM(amount) … FROM payments WHERE payment_status = 'SUCCESS' AND event_at >= '2026-06-01' AND event_at < '2026-07-01' GROUP BY payment_method`. The aggregate guard rejected its non-aggregated `SELECT DISTINCT payment_status` query. The provider then failed before Gemini wrote an explanation, so the rule-based fallback answered with a metric definition | 9 (503, 200, timeout, 200, 200, 200, timeout, 503, timeout) | 15,752 / 166 | 630 s |
| 1. February to March recovery and rollout | 4 | **Not counted (fallback).** Gemini called `root_cause`, `pilot_design`, `compare_periods` ×2 and `search_documents` before the provider failed | 6 (200, timeout, 200, 503, 503, 503) | 10,600 / 176 | 237 s |
| 1. (retry) | 5 | **Not counted (fallback).** Gemini called `root_cause`, `pilot_design`, `calculate_metric` ×2 and `search_documents`, then hit the daily quota | 4 (200, timeout, 200, 429) | 10,335 / 140 | 210 s |

The total for 18 December was 21 HTTP requests and 43,032 input / 550 output tokens on successful calls, at no cost (free tier). The daily free-tier limit was reached after about 20 requests.

Independent check (pandas on `data/demo/release/feature/recovery_payment_base_v1.csv`, SUCCESS rows):
- **Demo 3, June 2026:** CARD 40 / ₹913,402.32; CASH 33 / ₹598,379.95; NACH 59 / ₹1,209,697.21; NETBANKING 41 / ₹791,580.97; UPI 156 / ₹3,271,473.56; total **329 / ₹6,784,534.01**. Run offline through the project toolbox, Gemini's attempt-4 SQL returns these exact rows and `verified_totals` of 329 and ₹6,784,534.01.
- **Demo 1:** gross recovery ₹5,685,490.98 (February, 28 days) and ₹5,901,646.22 (March, 31 days), +3.80%; per day ₹203,053.25 and ₹190,375.68, −6.24%. The rule-based fallback states these figures correctly, but it is not a model answer.

What remains unverified live:
- Whether Gemini's own explanation uses `verified_totals` (so that the 329 total, rather than the earlier 369, reaches the final answer). The SQL and tool totals are correct; Gemini never wrote the explanation on 18 December.
- A Gemini-written root-cause answer.

The grounding check still withholds any explanation whose figures are not found in a tool result, as it did with 369 in attempt 2. The live benchmark was not run.
