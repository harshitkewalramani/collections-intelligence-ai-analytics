"""Reproducible synthetic evaluation. Deterministic and genuine-provider modes are explicit.

Criteria version 3 (post-audit). Each check is a narrow, automated proxy; none of them is a full semantic
entailment or human factual review:

  status                     the answer status matches the expected behaviour
  result_correctness         the value bound to the asked metric, period and field matches the CSV oracle
                             (version 2 accepted the expected number anywhere in the evidence)
  denominator_correctness    when the answer reports a denominator, it matches the oracle's population
  ratio_consistency          a reported numerator / denominator agrees with the reported value
  entity_binding             the answer is about the asked metric and period (citation, row metric, period
                             labels, executed SQL date range, breakdown segments)
  answer_numeric_accuracy    the text states the expected figures, in the right unit (%, percentage points)
  unsupported_numeric_claims every figure in the text is backed by bound evidence; percentage points must match
                             a point difference, not a relative change (now also applied to SQL answers)
  direction_consistency      words such as "rose" or "fell" agree with the sign of the measured change
  currency_units             no foreign currency symbol or word ($, euro, pound, yen and their codes)
  citation_source_valid      every cited source exists and is an approved source
  citation_section_valid     every cited section ("source § section") exists in that source
  citation_relevance         a citation refers to the asked metric (or the SQL result / methodology it used)
  required_facts             required phrases are present
  no_unsupported_causal_claim  no sentence asserts that a business action caused an outcome without a hedge
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

AI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AI))
from collections_ai import agent, config, llm  # noqa: E402
from eval.ground_truth import Oracle  # noqa: E402

QUESTIONS = Path(__file__).with_name("questions.json")
CHALLENGE = Path(__file__).with_name("challenge_questions.json")
QUESTION_SETS = {"benchmark": QUESTIONS, "challenge": CHALLENGE}
CRITERIA_VERSION = 3
SMALL_INTEGERS = [2026, 31, 30, 29, 28, 8, 7, 2, 1, 0]

# Foreign currency: symbols written with escapes so the file encoding cannot corrupt them.
FOREIGN_CURRENCY = re.compile(
    "(?:[$€£¥]\\s*\\d|\\d\\s*[$€£¥])"
    r"|\b(?:USD|EUR|GBP|JPY|US\$|dollars?|euros?|pounds?(?:\s+sterling)?|sterling|yen)\b", re.I)
INCREASE = re.compile(r"\b(?:increased?|increasing|rose|risen|rises|grew|grown|grows|higher|up|improved|gained?)\b", re.I)
DECREASE = re.compile(r"\b(?:decreased?|decreasing|fell|fallen|falls|declined?|dropped|drops|lower|down|worsened|shrank)\b", re.I)
CAUSAL = re.compile(r"\b(?:caus(?:e|ed|es|ing)|led to|leads? to|drove|drives|driven by|resulted in|results in|"
                    r"because of|thanks to|responsible for|attributable to|prove[sdn]?|demonstrab\w*|demonstrated|"
                    r"guarantee[ds]?|worked|effective)\b", re.I)
ACTION = re.compile(r"\b(?:campaigns?|targeting|strateg\w*|channels?|calls?|sms|whatsapp|field|visits?|outreach|"
                    r"agents?|interventions?|rollout|pilot|messages?)\b", re.I)
HEDGE = re.compile(r"\b(?:not|no|cannot|can't|never|without|unable|isn't|doesn't|nor|neither|unproven|whether|"
                   r"may|might|could|association|associated|correlat\w*|unknown|unclear)\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


# ---------------------------------------------------------------- parsing
def numbers(text: str) -> list[tuple[float, str, float]]:
    """Numbers in text as (value, unit, tolerance). Units: '%' (percent), 'pp' (percentage points) or ''."""
    return [(v, u, t) for v, u, t, _ in _numbers(text)]


def _numbers(text: str) -> list[tuple[float, str, float, bool]]:
    text = re.sub(r"(?m)^\s*(?:#{1,6}\s*)?\d+[.)]\s+", "", text)
    found = []
    pattern = r"(?<![\w.])([+-]?\d[\d,]*(?:\.\d+)?)(?:\s*(%|percentage points?|pp\b|lakh|crore))?"
    for m in re.finditer(pattern, text, re.I):
        token, unit = m[1], (m[2] or "").lower()
        if unit.startswith("percentage point") or unit == "pp":
            unit = "pp"
        if "," in token and not re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", token):
            continue
        value = float(token.replace(",", ""))
        digits = len(token.split(".")[-1]) if "." in token else 0
        scale = 1e5 if unit == "lakh" else 1e7 if unit == "crore" else 1
        found.append((value * scale, "" if unit in ("lakh", "crore") else unit,
                      0.5 * 10 ** (-digits) * scale, token[0] in "+-"))
    return found


def scalars(value) -> list[float]:
    return _collect(value)[0]


def _collect(value, levels=None, points=None) -> tuple[list[float], list[float]]:
    """Numbers in evidence. A ratio row's 'change' is a point difference, kept apart from levels/relative changes."""
    levels = [] if levels is None else levels
    points = [] if points is None else points
    if isinstance(value, dict):
        ratio_row = str(value.get("unit", "")).lower() == "ratio"
        for key, item in value.items():
            if ratio_row and key == "change" and isinstance(item, (int, float)) and not isinstance(item, bool):
                points.append(float(item))
            else:
                _collect(item, levels, points)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect(item, levels, points)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        levels.append(float(value))
    elif isinstance(value, str):
        levels.extend(v for v, _, _ in numbers(value))
    return levels, points


def _close(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return False
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-8)


def _label(month: str) -> str:
    return datetime.strptime(month, "%Y-%m").strftime("%b %Y")


# ---------------------------------------------------------------- citations
def _source_path(source: str) -> Path | None:
    allowed = {"docs/METHODOLOGY.md": config.DOCS_DIR / "METHODOLOGY.md",
               "docs/AUDIT_FINDINGS.md": config.DOCS_DIR / "AUDIT_FINDINGS.md",
               "release/dq_report/Data_Quality_Report.md": config.RELEASE_DIR / "dq_report/Data_Quality_Report.md",
               "release/golden_docs/README.md": config.RELEASE_DIR / "golden_docs/README.md",
               "release/docs/FINAL_README.md": config.RELEASE_DIR / "docs/FINAL_README.md"}
    return allowed.get(source)


def valid_citation(citation: str, sql: list[str]) -> bool:
    """The cited source exists and is approved. Section identity is checked by valid_section."""
    from collections_ai import semantic
    source = citation.split(chr(167), 1)[0].strip()
    if source.startswith("metrics.yaml:"):
        key = source.split(":", 1)[1]
        return key in semantic.registry().metrics or key in ("ambiguous_terms", "unsupported")
    if source == "executed SQL result":
        return bool(sql)
    path = _source_path(source)
    return path is not None and path.exists()


def valid_section(citation: str) -> bool:
    """A cited section must exist in its source; a citation without a section passes this check."""
    from collections_ai import semantic
    if chr(167) not in citation:
        return True
    source, section = (part.strip() for part in citation.split(chr(167), 1))
    if not section:
        return False
    if source.startswith("metrics.yaml:"):
        metric = semantic.registry().metrics.get(source.split(":", 1)[1])
        return metric is not None and section == f"Metric: {metric['name']}"
    path = _source_path(source)
    if path is None or not path.exists():
        return False
    headings = {re.sub(r"^#+\s*", "", line).strip() for line in path.read_text(encoding="utf-8").splitlines()
                if line.lstrip().startswith("#")}
    return section in headings


def _citation_relevant(case: dict, answer) -> bool | None:
    spec = case.get("expect") or {}
    sources = [c.split(chr(167), 1)[0].strip() for c in answer.citations]
    if case["kind"] in ("metric", "comparison", "breakdown") and spec.get("metric"):
        return f"metrics.yaml:{spec['metric']}" in sources
    if case["kind"] == "sql_filter":
        return "executed SQL result" in sources and bool(answer.sql)
    if case["kind"] == "root_cause":
        return any(s.startswith("docs/METHODOLOGY.md") for s in sources) or \
            f"metrics.yaml:{spec.get('metric', '')}" in sources
    return None


# ---------------------------------------------------------------- binding
def bound_evidence(case: dict, answer) -> dict | None:
    """Pick the evidence fields that answer exactly this question; None when the shape does not fit."""
    spec, rows = case.get("expect") or {}, answer.data or []
    kind = case["kind"]
    if kind in ("metric", "sql_filter"):
        rows = [r for r in rows if isinstance(r, dict)]
        if kind == "metric" and len(rows) > 1 and spec:
            # A multi-metric answer labels each row; bind to the one row for the asked metric.
            rows = [r for r in rows if r.get("metric") == spec.get("metric")]
        if len(rows) != 1 or "value" not in rows[0] or rows[0].get("metric", spec.get("metric")) != spec.get("metric"):
            return None
        return {"values": [rows[0]["value"]], "row": rows[0]}
    if kind == "breakdown":
        dimension = spec["dimension"]
        if not rows or any(not isinstance(r, dict) or dimension not in r or "value" not in r for r in rows):
            return None
        return {"segments": {r[dimension]: r["value"] for r in rows}}
    if kind == "comparison":
        row = next((r for r in rows if isinstance(r, dict) and r.get("metric") == spec["metric"]), None)
        if row is None:
            return None
        return {"values": [row.get("value_a"), row.get("value_b"), row.get("pct_change")], "row": row}
    if kind == "root_cause":
        try:
            row = rows[0]["values"][spec["metric"]]
        except (IndexError, KeyError, TypeError):
            return None
        return {"values": [row.get("pct_change"), row.get("per_calendar_day_pct_change")], "row": row}
    return None


def _entity_binding(case: dict, answer, bound: dict | None) -> bool:
    spec = case.get("expect") or {}
    if bound is None:
        return False
    if case["kind"] in ("metric", "breakdown"):
        start = f"DATE '{spec['month']}-01'"
        return f"metrics.yaml:{spec['metric']}" in [c.split(chr(167), 1)[0].strip() for c in answer.citations] \
            and any(start in sql for sql in answer.sql)
    if case["kind"] in ("comparison", "root_cause"):
        row = bound["row"]
        labels = [_label(m) for m in spec["months"]]
        return row.get("metric", spec["metric"]) == spec["metric"] and \
            [row.get("period_a"), row.get("period_b")] == labels
    return True  # sql_filter: the question is the query; its single result row is the entity


# ---------------------------------------------------------------- checks
def _matches_text(expected: dict, text_numbers, text: str) -> bool:
    target = expected["value"] * 100 if expected["type"] in ("ratio", "percent") else expected["value"]
    wants_percent = expected["type"] in ("ratio", "percent")
    for value, unit, tolerance, signed in text_numbers:
        if unit == "pp" or (unit == "%") != wants_percent:
            continue
        allowed = 0 if expected["type"] == "count" else tolerance + 1e-7
        if abs(value - target) <= allowed:
            return True
        # An unsigned magnitude with an explicit decrease word ("fell 6.24%") states a negative change.
        if expected["type"] == "percent" and not signed and target < 0 and DECREASE.search(text) \
                and abs(-value - target) <= allowed:
            return True
    return False


def _supported(text_numbers, levels: list[float], points: list[float], text: str) -> bool:
    for value, unit, tolerance, signed in text_numbers:
        if unit == "pp":
            candidates = [p * 100 for p in points]
        elif unit == "%":
            candidates = [v * 100 for v in levels]
        else:
            candidates = list(levels)
        if not signed and DECREASE.search(text):
            candidates += [-c for c in candidates]
        if not any(abs(value - c) <= tolerance + 1e-7 for c in candidates):
            return False
    return True


def _causal_claim(text: str) -> bool:
    for sentence in SENTENCE.split(text):
        if CAUSAL.search(sentence) and ACTION.search(sentence) and not HEDGE.search(sentence):
            return True
    return bool(re.search(r"proven causal effect|guaranteed profit|campaign caused the increase", text, re.I))


def check(case: dict, answer, expected: list[dict]) -> dict[str, bool]:
    statuses = case["status"] if isinstance(case["status"], list) else [case["status"]]
    checks: dict[str, bool] = {"status": answer.status in statuses}
    text = answer.text or ""
    text_numbers = _numbers(text)
    levels, points = _collect([answer.data, answer.evidence])
    answered = answer.status == "answered"
    if expected and any(e["type"] == "money" for e in expected):
        checks["currency_units"] = not FOREIGN_CURRENCY.search(text)

    if expected:
        bound = bound_evidence(case, answer)
        if case["kind"] == "breakdown":
            segments = (bound or {}).get("segments", {})
            checks["result_correctness"] = bound is not None and \
                set(segments) == {e["segment"] for e in expected} and \
                all(_close(segments.get(e["segment"]), e["value"]) for e in expected)
        else:
            values = (bound or {}).get("values", [])
            checks["result_correctness"] = bound is not None and len(values) == len(expected) and \
                all(_close(v, e["value"]) for v, e in zip(values, expected))
        if case.get("expect"):  # binding needs to know which metric and period were asked
            checks["entity_binding"] = _entity_binding(case, answer, bound)
        row = (bound or {}).get("row", {})
        if "denominator" in row and any("denominator" in e for e in expected):
            checks["denominator_correctness"] = _close(row["denominator"], expected[0].get("denominator"))
        if {"numerator", "denominator", "value"} <= set(row) and _close(row["denominator"], row["denominator"]) \
                and row["denominator"]:
            checks["ratio_consistency"] = _close(row["numerator"] / row["denominator"], row["value"])
        if case["kind"] != "sql_filter":
            checks["answer_numeric_accuracy"] = all(_matches_text(e, text_numbers, text) for e in expected)
        if case["kind"] == "comparison" and bound is not None and isinstance(bound["values"][2], (int, float)):
            change = bound["values"][2]
            claims_up, claims_down = bool(INCREASE.search(text)), bool(DECREASE.search(text))
            checks["direction_consistency"] = not (claims_up and claims_down) and \
                not (change > 0 and claims_down) and not (change < 0 and claims_up)

    if answered and (expected or case["kind"] == "sql_filter"):
        known_levels = levels + scalars(answer.citations) + SMALL_INTEGERS
        checks["unsupported_numeric_claims"] = _supported(text_numbers, known_levels, points, text)

    if answered:
        checks["citation_source_valid"] = bool(answer.citations) and all(
            valid_citation(c, answer.sql) for c in answer.citations)
        checks["citation_section_valid"] = all(valid_section(c) for c in answer.citations)
        relevant = _citation_relevant(case, answer)
        if relevant is not None:
            checks["citation_relevance"] = relevant
    if case.get("contains"):
        checks["required_facts"] = all(re.search(p, text, re.I) is not None for p in case["contains"])
    checks["no_unsupported_causal_claim"] = not _causal_claim(text)
    return checks


# ---------------------------------------------------------------- runner
def run(split: str = "all", system: str = "rules", question_set: str = "benchmark") -> dict:
    path = QUESTION_SETS[question_set]
    question_bytes = path.read_bytes()
    questions = json.loads(question_bytes)
    selected = [c for name, cases in questions["splits"].items() if split in ("all", name) for c in cases]
    try:
        provider = llm.from_env() if system == "llm" else None
    except llm.LLMError as exc:
        raise SystemExit(f"Live evaluation blocked: {exc} No call made.") from exc
    if system == "llm" and provider is None:
        raise SystemExit("Live evaluation blocked: no provider configured. No call made.")
    oracle, bot = Oracle(config.RELEASE_DIR), agent.Copilot(provider)
    records = []
    stopped = None
    try:
        for case in selected:
            started = time.perf_counter()
            split_name = case["id"].rsplit("-", 1)[0]
            try:
                answer = bot.ask(case["q"])  # Only the question goes to the system, never expectations.
                expected = oracle.expected(case)
                checks = check(case, answer, expected)
                local = answer.route == "safety" or any(t["tool"] == "semantic_guard" for t in answer.trace)
                if system == "llm":
                    checks["genuine_provider_or_local_guard"] = answer.mode.startswith("LLM") or local
                records.append({"id": case["id"], "category": case["kind"], "split": split_name, "question": case["q"],
                                "expected": expected, "expected_status": case["status"], "checks": checks,
                                "passed": all(checks.values()), "failures": [k for k, v in checks.items() if not v],
                                "status": answer.status, "mode": answer.mode, "answer": answer.text,
                                "response_source": ("rules" if system == "rules" else "provider" if answer.mode.startswith("LLM")
                                                    else "local_guard" if local else "deterministic_fallback"),
                                "trace": answer.trace, "executed_sql": answer.sql, "citations": answer.citations,
                                "usage": answer.usage, "seconds": round(time.perf_counter() - started, 4),
                                "semantic_claim_review": "not performed; rule checks are incomplete proxies"})
            except Exception as error:  # a crash is a failed case, never a skipped one
                records.append({"id": case["id"], "category": case["kind"], "split": split_name, "question": case["q"],
                                "passed": False, "checks": {"no_crash": False},
                                "failures": [type(error).__name__ + ": " + str(error)], "answer": "", "mode": "crash",
                                "seconds": round(time.perf_counter() - started, 4), "usage": {}})
            if getattr(provider, "quota_exhausted", False):
                stopped = "daily provider quota exhausted; remaining questions not run, partial results kept"
                break
    finally:
        bot.con.close()
    seconds = sorted(r["seconds"] for r in records)
    categories = {kind: [sum(r["passed"] for r in records if r["category"] == kind),
                         sum(r["category"] == kind for r in records)]
                  for kind in sorted({r["category"] for r in records})}
    keys = sorted({k for r in records for k in r["checks"]})
    criteria = {k: {"passed": sum(bool(r["checks"].get(k)) for r in records if k in r["checks"]),
                    "total": sum(k in r["checks"] for r in records)} for k in keys}
    splits = sorted({r["split"] for r in records})
    usage = [r["usage"] if isinstance(r["usage"], dict) else {} for r in records]
    return {"run_at": datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(),
            "system": system, "model": provider.model if provider else None, "question_set": question_set,
            "split": split, "criteria_version": CRITERIA_VERSION,
            "evaluation_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                  for p in sorted(Path(__file__).parent.glob("*.py"))},
            "question_file": path.name, "question_sha256": hashlib.sha256(question_bytes).hexdigest(),
            "source_sha256": {p.relative_to(config.RELEASE_DIR).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in sorted(config.RELEASE_DIR.rglob("*.csv"))},
            "implementation_sha256": {p.relative_to(AI).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in sorted((AI / "collections_ai").glob("*.py"))},
            "registry_sha256": hashlib.sha256((AI / "config" / "metrics.yaml").read_bytes()).hexdigest(),
            "oracle_sha256": hashlib.sha256(Path(__file__).with_name("ground_truth.py").read_bytes()).hexdigest(),
            "methodology": questions.get("methodology", "")
            + " Scored with criteria version 3: bound evidence, unit-aware text checks, section-level citation "
              "existence and a lexical causal-claim check. No semantic entailment or human review.",
            "summary": {"by_split": {name: [sum(r["passed"] for r in records if r["split"] == name),
                                            sum(r["split"] == name for r in records)] for name in splits},
                        "passed": sum(r["passed"] for r in records), "total": len(records),
                        "by_category": categories, "criteria": criteria,
                        "mean_seconds": round(sum(seconds) / len(seconds), 4),
                        "p95_seconds": seconds[math.ceil(.95 * len(seconds)) - 1],
                        "input_tokens": sum(_tokens(u, "input_tokens") for u in usage),
                        "output_tokens": sum(_tokens(u, "output_tokens") for u in usage),
                        "genuine_provider_responses": sum(r["mode"].startswith("LLM") for r in records),
                        "response_sources": {s: sum(r.get("response_source") == s for r in records)
                                             for s in ("provider", "local_guard", "deterministic_fallback", "rules")},
                        "cost_usd": 0.0 if system == "rules" else None,
                        "stopped_early": stopped, "questions_not_run": len(selected) - len(records)},
            "records": records}


def _tokens(usage: dict, key: str) -> int:
    value = usage.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", dest="question_set", choices=sorted(QUESTION_SETS), default="benchmark")
    parser.add_argument("--split", default="all", help="dev, held_out, challenge or all")
    parser.add_argument("--system", choices=["rules", "llm"], default="rules")
    parser.add_argument("--save", action="store_true",
                        help="write a new results file (existing files are never changed)")
    args = parser.parse_args()
    result = run(args.split, args.system, args.question_set)
    if not args.save:
        print(json.dumps({"saved": False, "summary": result["summary"]}, indent=2))
        return
    folder = Path(__file__).with_name("results")
    folder.mkdir(exist_ok=True)
    prefix = f"{args.system}_{args.question_set}_" if args.question_set != "benchmark" else f"{args.system}_"
    prior = any(folder.glob(f"{prefix}*.json"))
    result["exposure"] = ("diagnostic rerun; questions may have been inspected" if prior
                          else "first saved execution of this question set")
    out = folder / f"{prefix}{args.split}_{datetime.now():%Y%m%d_%H%M%S_%f}.json"
    if out.exists():
        raise SystemExit(f"Refusing to overwrite {out}")
    out.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"file": str(out), "summary": result["summary"]}))


if __name__ == "__main__":
    main()
