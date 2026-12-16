# Synthetic evaluation methodology

Measured results are in the sections below and in [TESTING.md](TESTING.md). Frozen splits live in ai_copilot/eval/questions.json. Expected values are independently computed by eval/ground_truth.py from generated CSVs, never imported from metric SQL or sent to the copilot. The same author wrote the implementation and cases; split questions share template families. No complete independence or broad accuracy claim follows.

Numeric result correctness checks response evidence against independent expected values. Text numeric checks permit declared display rounding and unit scaling; counts are exact. Currency must remain INR. Citation checks establish approved existing source identifiers, not full semantic entailment. Required words and limited causal-claim patterns are explicit factual proxies. Unsupported numeric-claim checks cannot detect every semantic hallucination. Fields marked semantic_claim_review are unreviewed, not implicitly passed.

The first rules artifact scored 52/60. Corrected criteria/evidence yielded 60/60 on a diagnostic rerun. First artifacts and hashes are retained. Genuine provider evaluation has not been executed: no live model accuracy, latency, tokens or billing has been measured. Rules mode never constructs a provider. Live mode requires explicit local configuration, and provider fallback fails the live criterion unless the response is a labelled local safety/semantic guard.

Runner records aware IST timestamps, source/question/implementation/oracle hashes, configuration, per-case checks, all failures, mean/P95 latency and provider usage. It does not send held-out question sets or expected values to retrieval or prompts. Saved reports contain expected values for reproducibility; anyone inspecting them must regard those cases as exposed. Only generate fresh independently authored cases for later held-out claims.

## Post-audit update, 16 December 2026 (criteria version 3)

The scorer was rewritten after an internal review of the evaluation found that it could pass answers that were weakly bound to the asked metric, period or unit.

**Criteria.** Each criterion is reported separately:
- `status`
- `result_correctness`, with evidence bound to the asked metric, period and segment
- `entity_binding`
- `denominator_correctness` and `ratio_consistency`
- `answer_numeric_accuracy` (unit-aware: `pp` is distinct from `%`)
- `unsupported_numeric_claims`
- `direction_consistency`
- `currency_units` (INR only)
- `citation_source_valid`, `citation_section_valid` and `citation_relevance`
- `required_facts`
- `no_unsupported_causal_claim`

These criteria are proxies. They do not prove semantic entailment.

**Saved rules-mode runs.** The two earlier artifacts are unchanged and their SHA-256 was verified.

| Set | Artifact | Result |
|---|---|---|
| Frozen benchmark (30 dev + 30 held-out, diagnostic: inspected) | `rules_all_20261216_165802_993294.json` | 60/60 |
| Post-audit challenge set (24 cases, same author, not blind) | `rules_challenge_all_20261216_165811_175280.json` | 20/24 |

**Challenge failures, kept as real limitations:**
- 05: share of payment attempts that succeeded (abstains)
- 06: distinct paying accounts (abstains)
- 14: a causal "prove" question is answered with an irrelevant passage
- 24: "best channel" abstains without the needed caveat

**Expectation change.** The expectation for challenge-16 was widened to refused or error before the first saved run. The case records this.

**Live LLM accuracy has not been measured.** To run the evaluation against a live provider, see [INTEGRATION_SETUP.md](INTEGRATION_SETUP.md).

Commands:

```powershell
.venv/Scripts/python.exe ai_copilot/eval/run_eval.py --set benchmark --system rules          # print only
.venv/Scripts/python.exe ai_copilot/eval/run_eval.py --set challenge --system rules --save   # new timestamped file
```

## Post-correction diagnostic runs, 16 December 2026 (after the routing fixes)

The four challenge failures above were investigated and fixed with general changes, none tied to a specific question:
- **Intent patterns** in `metrics.yaml` let paraphrased questions resolve to the right governed metric. This fixed challenge-05 and challenge-06.
- **General causal-claim detection** makes the copilot abstain on causal conclusions, reporting channel association figures where they exist. This fixed challenge-14.
- **A clarification request** for "best/performs" questions that name no measure. This fixed challenge-24.
- **A wording-aware comparison baseline**: "March compared with February" now uses February as the base month.

`test_copilot_routing.py` covers these with new phrasings, checked against the CSV oracle and a separate Python calculation.

| Set | Artifact | Result |
|---|---|---|
| Benchmark | `rules_all_20261216_173415_318665.json` | 60/60 |
| Challenge | `rules_challenge_all_20261216_173421_602534.json` | 24/24 |

**These are post-correction diagnostics, not blind accuracy.** The challenge cases were seen before the fixes, so they no longer measure generalisation. The earlier artifacts (52/60, 60/60, 60/60 and 20/24) are unchanged and their SHA-256 was verified. A credible accuracy figure needs new cases written by someone else who has not seen the implementation.

Each record now has a `response_source` field (`rules`, `provider`, `local_guard` or `deterministic_fallback`), and the summary counts them, so live provider answers are never mixed up with fallback.
