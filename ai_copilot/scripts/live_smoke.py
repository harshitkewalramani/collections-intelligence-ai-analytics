"""Run five genuine provider demonstrations, or stop clearly when credentials are absent.

Use only an unbilled Gemini project unless paid calls were separately approved.
Output is local and ignored. Never silently count deterministic fallback as live success.
"""
from __future__ import annotations

import argparse
import json
import datetime as dt
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collections_ai import agent, llm  # noqa: E402

QUESTIONS = [
    "Why did recovery increase between February and March, and should management approve the proposed rollout?",
    "Retrieve the project methodology and explain the difference between gross and campaign-attributed recovery.",
    "For June 2026, summarize successful payment counts and recovered rupees by payment method, showing the SQL.",
    "Show the lineage of attributed recovery",
    "What were the minutes of the board meeting last Tuesday?",
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", type=int, choices=range(1, 6), action="append", help="Run selected demonstrations, preserving a separate attempt file")
    parser.add_argument("--output", type=Path, default=Path(f"ai_copilot/build/live_smoke_{dt.datetime.now():%Y%m%d_%H%M%S_%f}.json"))
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Output already exists; use a new filename to preserve earlier attempts.")
    try:
        provider = llm.from_env()
    except llm.LLMError as exc:
        raise SystemExit(f"LIVE EXECUTION BLOCKED: {exc}") from exc
    if provider is None:
        raise SystemExit("LIVE EXECUTION BLOCKED: configure LLM_PROVIDER and a local API key in .env")
    bot = agent.Copilot(provider)
    selected = args.demo or list(range(1, 6))
    records = []
    for n in selected:
        sent, logged = getattr(provider, "requests_sent", None), len(getattr(provider, "status_log", []))
        record = {**asdict(bot.ask(QUESTIONS[n - 1])), "demo": n, "model": getattr(provider, "model", None)}
        if sent is not None:  # raw HTTP requests for this demonstration, retries and failures included
            record["provider_requests"] = provider.requests_sent - sent
            record["provider_statuses"] = provider.status_log[logged:]
        records.append(record)
        if getattr(provider, "quota_exhausted", False):
            print("Daily provider quota exhausted: stopping, remaining demonstrations not run.")
            break
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(records, indent=2, default=str))
    expected_status = ["answered", "answered", "answered", "answered", "abstain"]
    required_tools = [{"root_cause", "pilot_design"}, {"search_documents"}, {"run_sql"}, {"graph_query"}, set()]
    failed = []
    for record in records:
        index = record["demo"] - 1
        used = {t["tool"] for t in record["trace"] if t.get("ok")}
        if (not record["mode"].startswith("LLM") or record["status"] != expected_status[index]
                or record["warnings"] or not required_tools[index] <= used or "submit_answer" not in used):
            failed.append(index + 1)
    print("Demonstrations failing semantic/status/tool checks:", failed)
    print(f"Genuine provider responses: {sum(r['mode'].startswith('LLM') for r in records)}/{len(records)}")
    print(args.output)
    if failed:
        raise SystemExit("Live smoke requires review: provider failure, fallback, error or grounding warnings")


if __name__ == "__main__":
    main()
