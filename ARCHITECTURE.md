# Architecture

```
seeded generator → CSV package → schema/manifest validation → column-allow-listed DuckDB
   → governed metrics (semantic layer) / SQL templates / NetworkX graph (→ optional Neo4j) / FAISS index
   → guarded tools → copilot (rules mode, or Gemini / Anthropic) → Streamlit app
```

## Components

| Module (`ai_copilot/collections_ai/`) | Responsibility |
|---|---|
| `synthetic.py` | Seeded generator for the 19-file CSV package, with deliberate data-quality faults. Reads no external data. |
| `dataset.py`, `data.py` | Validates the package against its schema and SHA-256 manifest, then loads only allow-listed columns into DuckDB. The database is marked as synthetic. |
| `semantic.py` + `config/metrics.yaml` | Semantic layer: 14 metrics with expressions, denominators, allowed dimensions, caveats and refusals for unsupported topics. |
| `analysis.py`, `insights.py`, `experiment.py` | Root-cause decomposition, segment contributions, verified KPI changes and pilot sizing. |
| `quality.py` | Shared campaign-window check (inclusive calendar dates), used by the app, the root-cause caveats and the report. |
| `sqlsafe.py` | Text-to-SQL safety: SQLGlot parse, one aggregate `SELECT`, allow-listed tables, columns and functions, a timeout and a row cap. |
| `sqlcheck.py` | Runs the trusted SQL templates in `sql/` and reports the unsupported ones explicitly. |
| `tools.py` | 12 bounded tools exposed to the model, plus `verified_totals` for grouped SQL results. |
| `rag.py` | LangChain splitter, local FastEmbed embeddings and a FAISS index over the methodology, the metric registry and the data-quality documents. |
| `graph.py`, `neo4j_io.py` | NetworkX knowledge graph and ontology validation; Neo4j snapshot sync and named Cypher templates. |
| `llm.py` | Provider adapters (OpenAI-compatible for Gemini, Anthropic) with retry, backoff and quota handling. |
| `agent.py` | Copilot: guards, routing, the tool loop, the numerical grounding check and response-source labelling. |
| `privacy.py` | Redacts identifiers before any provider call. |

## Copilot request path

1. **Guards (no model call):** unsupported topics are declined with a reason, ambiguous terms such as "conversion" get a clarification request, and causal conclusions get an abstention.
2. **Rules mode (no provider):** deterministic routes for metrics, comparisons, root cause, recommendation, definitions, graph lineage and documents.
3. **Provider mode:** the model receives the question, the tool specifications and a system prompt that forbids it from doing its own arithmetic. Tool results are redacted and aggregated.
4. **Grounding:** every number in the draft answer must appear in a tool result; otherwise the answer is withheld with a warning.
5. **Labelling:** each answer records `response_source`: `rules`, `provider`, `local_guard` or `deterministic_fallback`.

## Neo4j

- **Namespace:** every node carries the `CollectionsEntity` label, and all queries are scoped to it.
- **Default sync:** a full snapshot replacement. All batches are written and obsolete entities and relationships pruned in one transaction; constraint creation is separate. If a relationship from outside the namespace would block a delete, the transaction rolls back instead of cascading.
- **`--merge`:** an explicit additive import.
- **Copilot access:** only through named, parameterized read templates (`statistics`, `relationships`, `metric_lineage`, `campaign_accounts`, `account_payments`).
- **Verified:** on a dedicated local Neo4j Community 5.26 instance (127.0.0.1:17687). The full sync matches NetworkX, and the native tests cover repeat imports, snapshot replacement, rollback and namespace isolation.

## Evaluation

- **Oracle:** `eval/ground_truth.py` is a separate CSV/Decimal oracle with no dependency on the semantic SQL.
- **Runner:** `eval/run_eval.py` sends only the question text, scores afterwards, and records source hashes, modes, response sources and every failure.
- **Not measured:** complete semantic entailment.

## Provider configuration

- Provider factories require an explicit model. There is no implicit model fallback and no built-in price table, so cost is reported as unknown unless prices are configured, and configured prices are estimates.
- A daily-quota error stops a run instead of retrying.
- Mocked-provider tests are never counted as live results.

## What is not committed

Generated data, the DuckDB database, caches, the graph export and credentials (`.env`, `.local/`) are all ignored by Git.
