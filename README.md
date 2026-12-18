# Collections Intelligence & AI Decision Support

An end-to-end analytics project for a loan-collections business. It takes raw, messy operational data, turns it into a reconciled analytical model with 14 governed business metrics, and answers one management question: **should a campaign strategy be scaled because recovery went up?** An AI copilot then lets a user ask questions in plain English, and it shows the SQL, sources and caveats behind every number.

> **All data in this repository is synthetic.** It is generated locally by a seeded generator (3,000 accounts, 1 Jan to 8 Aug 2026). The findings below describe that synthetic dataset and show the analytical method. They are not real business results.

![Executive overview](docs/screenshots/overview.png)

---

## 1. Project overview

| | |
|---|---|
| **Analytics** | SQL pipeline from raw to staging, clean, golden and metric layers; data-quality reconciliation; root-cause decomposition; campaign attribution; pilot sizing |
| **Semantic layer** | 14 governed metrics in one YAML registry, with explicit refusals for questions the data cannot answer |
| **AI copilot** | Tool-calling agent (Gemini through its OpenAI-compatible API, or Anthropic), RAG over methodology documents, read-only Text-to-SQL, and checks that every number in an answer is grounded in tool results |
| **Knowledge graph** | NetworkX graph of accounts, payments, campaigns, metrics and lineage (7,747 nodes, 28,642 relationships), mirrored to a local Neo4j with named Cypher queries |
| **Application** | Seven-page Streamlit app with a dark theme |
| **Evidence** | 326 passing automated tests, plus 8 optional native Neo4j tests skipped by default; an independent oracle that recomputes every metric; saved evaluation runs, including failed live-model attempts |

## 2. Business problem and objectives

Gross recovery rose from February to March, and management is considering scaling up the campaign strategy that was running at the time. Before anyone scales spend, an analyst has to answer:

1. **Is the increase real, or an artefact of how it is measured?** (calendar days, population, definitions)
2. **Can the data be trusted?** (duplicates, conflicting identifiers, campaign-window violations)
3. **Can the increase be attributed to the campaigns?** (attribution rules, causal limits)
4. **What should the business do next?** (a decision, with the evidence it still needs)

The project also asks whether an AI assistant can answer these questions **without inventing numbers or causal claims**.

## 3. Key analytical findings (synthetic dataset, Feb vs Mar 2026)

| Finding | Evidence |
|---|---|
| **The headline rise is a calendar effect.** Gross recovery rose **+3.80%** (₹56.85 lakh to ₹59.02 lakh), but recovery **per calendar day fell 6.24%**. March's three extra days account for more than the whole increase. | Root-cause decomposition: days × recovery per day |
| **Different definitions tell different stories.** Campaign-attributed recovery (30-day targeting rule) rose **+36.48%**, while targeted accounts **fell 8.46%** (650 to 595) and recovery per payer **fell 10.56%**. | Governed metrics `attributed_recovery`, `targeted_accounts`, `recovery_per_payer` |
| **Payments are not a funnel output.** **70.4%** of March payers (224 of 318) were neither targeted nor reached by an answered call that month. Treating reach, contact and payment as a funnel would overstate the campaigns' role. | Reach-and-overlap analysis |
| **The data needs reconciliation before use.** Of 2,837 raw payment rows, 28 exact duplicates were removed and 8 rows with conflicting IDs were quarantined, leaving 2,801. **9.27%** of comparable targeting rows (467 of 5,040) fall outside their campaign's dates. | `control/reconciliation_log.csv`, campaign-window check |
| **The data cannot support a causal or ROI conclusion.** There is no control group, no strategy-change date and no cost data. Borrower and agent identifiers are unreliable. | Data-quality catalogue, identifiability check |
| **A pilot would be underpowered.** Detecting a 10% lift needs about **26,192 accounts per arm**, but only **2,466** are eligible: at full enrolment the minimum detectable lift is about 46%. | Pilot design tool |

**Recommendation:** do not scale spend on the strength of this change. Fix identifiers, then run a randomized pilot with a revised power analysis (larger minimum effect, variance reduction or repeated waves).

## 4. Dashboard previews

| Root cause analysis | Ask your data (copilot) |
|---|---|
| ![Root cause analysis](docs/screenshots/root_cause.png) | ![Ask your data](docs/screenshots/ask.png) |
| **Knowledge graph explorer** | **Semantic metric dictionary** |
| ![Knowledge graph](docs/screenshots/graph.png) | ![Metric dictionary](docs/screenshots/metrics.png) |
| **AI evaluation** | **Data quality and governance** |
| ![AI evaluation](docs/screenshots/evaluation.png) | ![Governance](docs/screenshots/governance.png) |

Screenshots are of the app running on the synthetic data (Microsoft Edge, dark theme).

## 5. Core analytics and AI capabilities

**Analytics**
- **Layered SQL pipeline** ([sql/](sql/), [run order](sql/run_order.md)): raw audit, type casting and data contracts, payment deduplication, golden reconciliation and keys, metrics, forensic checks, driver analysis and an identifiability check.
- **Data-quality reconciliation:** row counts at every layer, exact-duplicate removal, quarantine of conflicting payment IDs, orphan-key checks and a campaign-window check ([methodology](docs/METHODOLOGY.md)).
- **Root-cause analysis:** gross recovery split three ways (days × rate, payers × rate per payer, targeted accounts × yield), plus segment contributions by DPD bucket, loan type and risk segment.
- **Campaign attribution:** a 30-day targeting rule kept separate from gross recovery, so the two are never mixed up.
- **Semantic layer** ([metrics.yaml](ai_copilot/config/metrics.yaml)): 14 metrics, each with an expression, a denominator, allowed dimensions, caveats and the SQL template it matches. Unsupported topics (agent productivity, borrower-level recovery, profitability, churn, causal campaign effect and others) are refused, with a reason.

**AI**
- **Tool calling:** 12 bounded tools: schema lookup, metric definition, metric calculation, period comparison, root cause, channel association, Text-to-SQL, graph queries, Cypher templates, document search, pilot design and business insights.
- **RAG:** LangChain text splitting, local FastEmbed embeddings and a FAISS index over the methodology, the metric registry and the data-quality documents. Answers cite their source and section.
- **Read-only Text-to-SQL:** every query is parsed with SQLGlot and must be one aggregate `SELECT` over allow-listed tables and columns. Writes, DDL, file access and system functions are rejected, and execution has a timeout and a row cap.
- **Numerical grounding:** any figure in a model's answer that does not appear in a tool result is flagged, and the answer is withheld. Grouped SQL results carry locally computed totals, so the model never does its own arithmetic.
- **Guards before any model call:** refusals for unsupported topics, clarification for ambiguous questions ("what is our conversion?") and abstention on causal claims.
- **Rules mode:** a deterministic copilot runs with no API key, so the whole app and test suite work offline.

## 6. System architecture

```mermaid
flowchart LR
    subgraph Data["Data layer"]
        G[Seeded synthetic<br/>generator] --> CSV[19-file CSV package<br/>raw / golden / control]
        CSV --> V[Schema & contract<br/>validation]
        V --> DB[(DuckDB<br/>10 tables)]
    end
    subgraph Analytics["Analytics layer"]
        DB --> SQL[SQL templates<br/>raw → golden → metrics]
        DB --> SEM[Semantic layer<br/>14 governed metrics]
        DB --> NX[NetworkX<br/>knowledge graph]
        NX -.optional sync.-> N4J[(Local Neo4j<br/>named Cypher)]
        DOCS[Methodology &<br/>metric docs] --> RAG[FAISS index<br/>local embeddings]
    end
    subgraph AI["AI layer"]
        TOOLS[12 guarded tools]
        SEM --> TOOLS
        NX --> TOOLS
        N4J --> TOOLS
        RAG --> TOOLS
        DB -->|read-only SQL| TOOLS
        TOOLS --> AG[Copilot agent<br/>guards + grounding]
        AG <--> LLM[Gemini / Anthropic<br/>or rules mode]
    end
    AG --> APP[Streamlit app<br/>7 pages]
    SEM --> APP
    ORA[Independent CSV oracle] -.verifies.-> SEM
```

More detail: [ARCHITECTURE.md](ARCHITECTURE.md).

## 7. End-to-end data pipeline

1. **Generate:** `synthetic.py` writes a 19-file package from seed 20260101, with deliberate faults: duplicate and conflicting payment IDs, conflicting borrower IDs, targeting outside campaign windows and premature promise-to-pay outcomes.
2. **Validate:** the package is checked against a schema and a manifest of SHA-256 hashes before loading.
3. **Load:** only allow-listed columns go into DuckDB, and the database is marked as synthetic.
4. **Transform:** the SQL templates run in a fixed order (raw audit → staging → clean → golden → metrics → forensics → drivers → counterfactual).
5. **Govern:** metrics are computed only through the semantic registry, and an independent Python/Decimal oracle recomputes all 14 metrics for every month (112 metric-months).
6. **Serve:** the Streamlit app, the copilot, the graph and an exportable Markdown report.

## 8. AI copilot workflow

```mermaid
sequenceDiagram
    participant U as User
    participant A as Copilot agent
    participant T as Guarded tools
    participant M as LLM (optional)
    U->>A: Question in plain English
    A->>A: Guards: unsupported topic? ambiguous? causal claim?
    alt guard triggers
        A-->>U: Refusal, clarification or abstention, with the reason
    else
        A->>M: Question + tool specs (IDs redacted)
        M->>T: Tool calls (metric, SQL, graph, RAG...)
        T-->>M: Verified values, SQL, citations
        M->>A: Draft answer
        A->>A: Grounding check: every number must appear in a tool result
        A-->>U: Answer + SQL + evidence + tool trace, or withheld with warnings
    end
```

Every answer is labelled with its source: `rules`, `provider` (a genuine model answer), `local_guard` or `deterministic_fallback`. A fallback answer is never presented as a model answer.

## 9. Knowledge graph and Neo4j

- **Ontology:** 12 node types (Account, Payment, Campaign, Metric, Table, SourceFile, DataQualityIssue and others) and 12 relationship types (`MADE_PAYMENT`, `TARGETED_IN`, `CALLED_BY`, `COMPUTED_FROM`, `DERIVED_FROM`, `AFFECTS` and others).
- **Uses:** metric lineage (metric → table → source file), campaign reach, account histories, and identifier conflicts (borrower IDs cited by payments that disagree with the account).
- **Neo4j:** `neo4j_sync.py` replaces the project's own namespace atomically, in batches, and rolls back if foreign relationships would block a delete. The copilot can run only named, parameterized Cypher templates, never free-form Cypher.
- **Verified:** on a dedicated local Neo4j Community 5.26 instance, the loaded graph matches NetworkX exactly (7,747 nodes, 28,642 relationships).

## 10. Technology stack

| Area | Tools |
|---|---|
| Data and SQL | Python 3.12, pandas, NumPy, DuckDB, SQLGlot |
| Semantic layer | YAML metric registry, Python |
| AI | Gemini (OpenAI-compatible endpoint), Anthropic SDK, LangChain, FAISS, FastEmbed, httpx |
| Graph | NetworkX, Neo4j 5 (Python driver, Cypher) |
| App | Streamlit |
| Testing | pytest, Streamlit AppTest |

## 11. Testing and evaluation evidence

Each kind of evidence is reported separately. None is presented as another.

| Kind | Result | Date |
|---|---|---|
| **Automated tests, default mode** (LLM providers mocked, native Neo4j off) | **326 passed, 8 skipped** (the 8 opt-in native Neo4j tests), 0 failed | 18 Dec 2026 |
| **Automated tests, native Neo4j enabled** | **332 passed, 0 skipped**, 0 failed (3 of 4 runs; one run had a single failure that did not reproduce). This was before the 2 request-counter tests were added; it has not been re-run since | 17 Dec 2026 |
| **Metric oracle** | 14 metrics × 8 months = **112/112** values match an independent CSV/Decimal recomputation | 17 Dec 2026 |
| **Reproducibility** | Two fresh generations are byte-identical (19/19 files) to each other and to the shipped package | 17 Dec 2026 |
| **SQL templates** | 16 templates: 14 executed, 2 explicitly unsupported (the synthetic data lacks the history fields they need), 0 failed | 17 Dec 2026 |
| **App** | All 7 pages render with 0 exceptions (Streamlit AppTest); earlier Edge browser check: 7/7 pages clean | 17 / 16 Dec 2026 |
| **Deterministic benchmark (rules mode, no LLM)** | 60/60 on the frozen benchmark; 24/24 on a 24-case challenge set (it was 20/24 before the routing fixes) | 16 Dec 2026 |
| **Live Gemini (free tier)** | Genuine Gemini responses in 4 of 15 attempted demonstrations; see below. **No live accuracy has been measured.** | 16 / 18 Dec 2026 |

**Read these carefully:**
- The benchmark scores are **diagnostics, not blind accuracy**. The same author wrote the cases and the code, and the challenge cases were inspected before the fixes.

**Live Gemini validation (free tier, `gemini-3.6-flash`):**

| Capability | Result |
|---|---|
| RAG with citations | **Demonstrated.** Gemini answered from the methodology documents with citations and no grounding warnings |
| Tool calling and Neo4j lineage | **Demonstrated.** Gemini called the graph tool and answered the lineage question from the local graph and Neo4j |
| Abstention | **Demonstrated.** Gemini searched the documents, found no evidence and declined to answer the question about board-meeting minutes |
| Text-to-SQL generation and execution | **Demonstrated.** Gemini wrote valid read-only aggregate SQL, and the result rows match an independent pandas check exactly (June 2026: 329 successful payments, ₹6,784,534.01). The read-only guard rejected one non-aggregated query |
| Text-to-SQL final numerical explanation | **Not confirmed.** On 16 December Gemini's explanation stated 369 payments instead of 329, and the grounding check withheld it. Results now include exact `verified_totals`, but on 18 December the provider failed before Gemini wrote an explanation |
| Root-cause recommendation | **Not demonstrated.** Gemini selected the right tools, but provider overload and the daily quota stopped every attempt. Only the rule-based fallback answered |

Provider overload (HTTP 503), timeouts and the daily free-tier quota (about 20 requests) interrupted the other attempts. Every fallback is labelled and none is counted as a model answer. All attempts, failures included, are in [integration setup](docs/INTEGRATION_SETUP.md#live-gemini-attempts-16-december-2026-executed-free-tier-no-billing-activated) and the [raw results](docs/evidence/live_gemini/).

Details: [testing](docs/TESTING.md), [evaluation](docs/EVALUATION.md), [integration setup and live attempts](docs/INTEGRATION_SETUP.md), [raw live results](docs/evidence/live_gemini/), [SQL run record](docs/SQL_CHECK.json), [integrity record](docs/INTEGRITY_CHECK.json), [browser record](docs/BROWSER_CHECK.json).

## 12. Repository structure

```
├── ai_copilot/
│   ├── app.py                  # Streamlit app (7 pages)
│   ├── collections_ai/         # Package: data, semantic layer, agent, tools, LLM adapters, RAG, graph, Neo4j, SQL safety
│   ├── config/metrics.yaml     # Semantic layer: 14 governed metrics and refusals
│   ├── eval/                   # Oracle, scorer, benchmark and challenge questions, saved results
│   ├── scripts/                # Data generation, report, Neo4j install and sync, live smoke test
│   ├── sql/                    # Demo query used by the copilot
│   └── tests/                  # pytest suite: 326 pass by default, 8 optional Neo4j tests skipped
├── sql/                        # Layered SQL templates (raw → golden → metrics → forensics)
├── docs/
│   ├── screenshots/            # App screenshots (synthetic data)
│   ├── synthetic_sample/       # First rows of every generated table
│   ├── evidence/live_gemini/   # Raw results of the live Gemini attempts, failures included
│   └── *.md, *.json            # Methodology, testing, evaluation, provenance, run records
├── ARCHITECTURE.md
├── LICENSE                     # MIT
└── THIRD_PARTY_NOTICES.md
```

## 13. Installation and execution

Requires Python 3.12. Commands are for Windows PowerShell; on macOS or Linux use `.venv/bin/python`.

```powershell
# 1. Environment
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r ai_copilot/requirements.txt

# 2. Generate the synthetic data and build the DuckDB database (offline)
.venv/Scripts/python.exe ai_copilot/scripts/make_demo_data.py

# 3. Run the app (rules mode: no API key needed)
.venv/Scripts/python.exe -m streamlit run ai_copilot/app.py --server.address 127.0.0.1 --server.port 8510

# 4. Run the tests
.venv/Scripts/python.exe -m pytest ai_copilot/tests -q

# 5. Run the deterministic benchmark
.venv/Scripts/python.exe ai_copilot/eval/run_eval.py --set benchmark --system rules
```

The first run downloads a small embedding model for RAG. After that, set `HF_HUB_OFFLINE=1` to run fully offline.

**Optional integrations:**
- **Gemini:** copy `.env.example` to `.env` and set `LLM_PROVIDER=gemini`, `GEMINI_API_KEY` and `LLM_MODEL`. The free tier is enough; do not enable billing. See [integration setup](docs/INTEGRATION_SETUP.md).
- **Neo4j:** `ai_copilot/scripts/local_neo4j.py` installs a portable Neo4j Community instance on 127.0.0.1:17687 with a random password. Then run `ai_copilot/scripts/neo4j_sync.py --load`.

## 14. Example questions for the copilot

Observed behaviour in rules mode (no LLM), except where marked.

| Question | What happens |
|---|---|
| *Why did recovery increase between February and March?* | Root-cause decomposition with the calendar effect and caveats |
| *Should management approve the proposed rollout?* | Recommendation against scaling, with pilot sizing and the missing evidence |
| *How many accounts were targeted in March?* | Governed metric (595), with SQL and source |
| *Gross recovery by loan type in March* | Metric broken down by an allowed dimension |
| *For June 2026, summarize successful payment counts and recovered rupees by payment method, showing the SQL.* | **With an LLM configured:** Text-to-SQL through `run_sql`, with locally verified totals. In rules mode, free-form SQL is not generated and a definition passage is returned instead. |
| *Explain the difference between gross and campaign-attributed recovery.* | Answers from the governed metric definitions; with an LLM, a RAG answer citing the methodology |
| *Show the lineage of attributed recovery.* | Graph lineage: metric → tables → source files |
| *Did the SMS campaign cause payments?* | Abstains: no control group, so a causal effect is not identifiable |
| *What is our conversion?* | Asks which conversion metric is meant |
| *Who is the best agent?* | Abstains: agent labels are not verified employee identities |

## 15. Limitations and responsible AI controls

**Limitations**
- The data is synthetic. Its rates are design choices, not real collections estimates.
- The analysis is associational. No causal effect, ROI or profitability is established, and the pilot is proposed, not run.
- Live model accuracy is unmeasured: free-tier quotas and outages stopped the live attempts before a live benchmark could run. A grounded live Gemini explanation for Text-to-SQL, and a live root-cause answer, have not been observed.
- The benchmark and challenge sets were written by the project author, so they do not measure generalisation. A credible accuracy figure needs blind cases written by someone else.
- The grounding check is heuristic. It catches numbers that appear in no tool result, not every semantic error.
- This is a portfolio project. It is not deployed and not production-hardened.

**Controls**
- Read-only, allow-listed, aggregate-only SQL, with a timeout and a row cap
- Named, parameterized Cypher only
- Refusal, clarification and causal-claim guards before any model call
- Numerical grounding, with answers withheld on failure
- Identifiers redacted before anything is sent to a provider; only synthetic, aggregated results leave the machine
- No implicit model or price defaults; a daily-quota error stops a run instead of retrying
- Every answer labelled with its source (rules, provider, guard or fallback)

## 16. Synthetic data, provenance and licensing

- **Data:** every record is generated by [synthetic.py](ai_copilot/collections_ai/synthetic.py) from a fixed seed. No real borrower, agent, payment or company record is included or used. See [synthetic data](docs/SYNTHETIC_DATA.md) and the [sample rows](docs/synthetic_sample/).
- **Provenance:** see [PROVENANCE.md](docs/PROVENANCE.md).
- **AI assistance:** parts of the code and documentation were written with AI coding assistants. I reviewed and tested the work, and all the results above come from commands that were actually run.
- **Licence:** [MIT](LICENSE). Third-party packages and optional runtimes keep their own licences: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
