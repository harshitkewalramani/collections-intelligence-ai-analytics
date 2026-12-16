"""Synthetic demonstration dataset, generated from scratch.

Nothing here is read from, copied from or transformed from the external private dataset. The generator
shares only the *structure* the pipeline needs: file layout, column names, and the status codes the
governed metrics filter on (SUCCESS, ANSWERED, ATTRIBUTED and so on). Every identifier carries a
``SYN-`` prefix, emails use the reserved ``example.invalid`` domain and phone numbers use the
invalid country code ``+00``.

Data quality faults (exact duplicates, conflicting ids, targeting outside campaign windows, payment
borrower_id mismatches, promise maturity anomalies) are injected at documented rates so that the
reconciliation and governance pages have something real to show. The rates are this generator's
own choices and say nothing about the external private data.
"""
from __future__ import annotations

import bisect
import csv
import hashlib
import json
import logging
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

GENERATOR_VERSION = 1
DEFAULT_SEED = 20260101
DEFAULT_ACCOUNTS = 3000
MANIFEST = "SYNTHETIC_DEMO.json"
DISCLAIMER = (
    "SYNTHETIC DEMONSTRATION DATA. Generated from a fixed random seed by "
    "ai_copilot/collections_ai/synthetic.py. It contains no "
    "real or transformed records, and its figures illustrate software behavior only.")

START = datetime(2026, 1, 1)
END = datetime(2026, 8, 9)  # exclusive; the window mirrors the period the application charts
LOAN_TYPES = [("PERSONAL", 60_000, 400_000), ("CREDIT_CARD", 20_000, 250_000), ("AUTO", 200_000, 900_000),
              ("CONSUMER_DURABLE", 15_000, 120_000), ("GOLD", 30_000, 300_000)]
DPD_BUCKETS = [0, 3, 10, 20, 35, 50, 70, 95, 130, 200]
CAMPAIGN_NAMES = ["DEMO_EARLY_REMINDER", "DEMO_MID_BUCKET", "DEMO_LATE_BUCKET", "DEMO_DIGITAL_NUDGE", "DEMO_FIELD_DRIVE"]
CAMPAIGN_CHANNELS = ["VOICE", "SMS", "WHATSAPP", "FIELD", "MIXED"]
TARGET_CHANNELS = ["VOICE", "SMS", "WHATSAPP", "FIELD"]
MONTH_FACTOR = {1: 1.00, 2: 0.96, 3: 1.04, 4: 1.00, 5: 1.07, 6: 1.02, 7: 1.09, 8: 1.00}

# Injected data quality rates (generator choices, documented in the package README).
RATES = {"targeting_outside_campaign_window": 0.12, "payment_borrower_mismatch": 0.03,
         "payment_borrower_missing": 0.01, "exact_duplicates": 0.01, "conflicting_ids": 0.003,
         "promise_maturity_anomaly": 0.03, "call_without_targeting": 0.20}

# release-relative path -> header. Paths and the columns the build reads match the pipeline contract.
FILES: dict[str, list[str]] = {
    "golden/dim_accounts.csv": ["account_id", "borrower_id", "loan_type", "principal_amount", "outstanding_amount",
                                "dpd", "risk_segment", "status", "opened_at"],
    "golden/dim_campaigns.csv": ["campaign_id", "campaign_name", "channel", "strategy_version", "start_at", "end_at"],
    "golden/golden_targeting.csv": ["target_id", "account_id", "campaign_id", "target_date", "priority",
                                    "recommended_channel", "status"],
    "golden/golden_calls.csv": ["call_id", "account_id", "event_at", "agent_id", "campaign_id", "direction",
                                "vendor_id", "call_status", "duration_sec", "fk_violation_flag"],
    "golden/golden_digital_events.csv": ["account_id", "event_at", "channel", "event_type", "template_code"],
    "golden/golden_field_visits.csv": ["visit_id", "account_id", "event_at", "agent_id", "visit_type", "outcome"],
    "golden/golden_ptp.csv": ["ptp_id", "account_id", "event_at", "agent_id", "promised_amount", "promised_date",
                              "status", "ptp_maturity_anomaly_flag"],
    "feature/recovery_payment_base_v1.csv": ["payment_id", "account_id", "borrower_id", "event_at", "amount",
                                             "payment_status", "payment_method", "provider_id", "payment_reference"],
    "attribution/attribution_results.csv": ["attribution_version", "touch_type", "account_id", "touch_timestamp",
                                            "payment_id", "payment_timestamp", "window_days", "attribution_status"],
    "control/reconciliation_log.csv": ["source_table", "raw_rows", "clean_rows", "exact_duplicates_removed",
                                       "quarantined_rows", "golden_active_rows"],
    "raw_snapshot/payments.csv": ["payment_id", "account_id", "borrower_id", "event_at", "amount",
                                  "payment_status", "payment_method", "provider_id", "payment_reference"],
    "raw_snapshot/calls.csv": ["call_id", "account_id", "event_at", "agent_id", "campaign_id", "direction",
                               "vendor_id", "call_status", "duration_sec"],
    "quarantine/payments_conflicting_ids.csv": ["payment_id", "account_id", "borrower_id", "event_at", "amount",
                                                "payment_status", "payment_method", "provider_id", "payment_reference"],
    "raw_snapshot/borrowers.csv": ["borrower_id", "name", "phone", "email"],
    "raw_snapshot/agents.csv": ["agent_id", "agent_name", "employee_code"],
}


def _ts(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _money(value: float) -> str:
    return f"{value:.2f}"


@dataclass
class _World:
    rng: random.Random
    n_accounts: int
    rows: dict[str, list[list]] = field(default_factory=dict)

    def rand_time(self, start: datetime, end: datetime) -> datetime:
        seconds = int((end - start).total_seconds())
        return start + timedelta(seconds=self.rng.randrange(max(seconds, 1)))


def _generate(seed: int, n_accounts: int) -> dict[str, list[list]]:
    w = _World(random.Random(seed), n_accounts)
    rng = w.rng
    n_borrowers = max(1, int(n_accounts * 0.85))
    n_agents = max(5, n_accounts // 50)
    borrowers = [f"SYN-BRW-{i:06d}" for i in range(1, n_borrowers + 1)]
    agents = [f"SYN-AGT-{i:06d}" for i in range(1, n_agents + 1)]
    vendors = [f"SYN-VND-{i:06d}" for i in range(1, 6)]

    # Accounts
    accounts, account_info = [], {}
    for i in range(1, n_accounts + 1):
        account_id = f"SYN-ACC-{i:06d}"
        loan, low, high = rng.choice(LOAN_TYPES)
        principal = rng.uniform(low, high)
        dpd = rng.choices(DPD_BUCKETS, weights=[18, 10, 12, 12, 11, 9, 9, 8, 6, 5])[0]
        risk = "LOW" if dpd < 30 else "MEDIUM" if dpd < 60 else "HIGH" if dpd < 120 else "NPA"
        status = rng.choices(["ACTIVE", "CLOSED", "PAID", "WRITEOFF"], weights=[86, 5, 6, 3])[0]
        outstanding = principal * rng.uniform(0.15, 0.9) if status in ("ACTIVE", "WRITEOFF") else principal * rng.uniform(0, 0.05)
        borrower = rng.choice(borrowers)
        opened = w.rand_time(datetime(2024, 1, 1), datetime(2025, 12, 1))
        accounts.append([account_id, borrower, loan, _money(principal), _money(outstanding), dpd, risk, status, _ts(opened)])
        account_info[account_id] = {"borrower": borrower, "dpd": dpd, "outstanding": outstanding, "status": status,
                                    "agent": rng.choice(agents)}
    account_ids = [a[0] for a in accounts]

    # Campaigns
    campaigns = []
    for i in range(1, 25):
        start = w.rand_time(datetime(2026, 1, 1), datetime(2026, 7, 15))
        end = min(start + timedelta(days=rng.randint(20, 60)), END - timedelta(seconds=1))
        campaigns.append([f"SYN-CMP-{i:06d}", rng.choice(CAMPAIGN_NAMES), rng.choice(CAMPAIGN_CHANNELS),
                          rng.choice(["v1", "v2", "v3"]), _ts(start), _ts(end)])

    # Targeting: past-due accounts are more likely to be selected
    eligible = [a for a in account_ids if account_info[a]["dpd"] > 0]
    targeting, targets_by_account = [], {}
    tid = 0
    for camp_id, _, channel, _, start_s, end_s in campaigns:
        start, end = datetime.fromisoformat(start_s), datetime.fromisoformat(end_s)
        for account_id in rng.sample(eligible, k=min(len(eligible), int(n_accounts * 0.07))):
            when = w.rand_time(start, end).date()
            if rng.random() < RATES["targeting_outside_campaign_window"]:
                when = when + timedelta(days=rng.choice([-1, 1]) * rng.randint(15, 45))
                when = min(max(when, START.date()), (END - timedelta(days=1)).date())
            tid += 1
            rec = channel if channel in TARGET_CHANNELS else rng.choice(TARGET_CHANNELS)
            row = [f"SYN-TGT-{tid:06d}", account_id, camp_id, when.isoformat(), rng.randint(1, 10), rec,
                   rng.choices(["QUEUED", "CONTACTED", "SKIPPED", "EXPIRED"], weights=[20, 50, 15, 15])[0]]
            targeting.append(row)
            targets_by_account.setdefault(account_id, []).append(row)
    targeting.sort(key=lambda r: (r[3], r[0]))

    # Calls: mostly follow targeting; some are unrelated outbound or inbound calls
    calls, answered = [], {}
    cid = 0

    def add_call(account_id: str, when: datetime, campaign: str, direction: str) -> None:
        nonlocal cid
        cid += 1
        info = account_info[account_id]
        p_answer = 0.45 if info["dpd"] < 30 else 0.33 if info["dpd"] < 90 else 0.22
        status = "ANSWERED" if rng.random() < p_answer else rng.choices(
            ["NO_ANSWER", "BUSY", "VOICEMAIL", "FAILED"], weights=[50, 18, 17, 15])[0]
        agent = info["agent"] if rng.random() < 0.85 else rng.choice(agents)
        duration = rng.randint(30, 600) if status == "ANSWERED" else rng.randint(0, 40)
        calls.append([f"SYN-CALL-{cid:06d}", account_id, _ts(when), agent, campaign, direction, rng.choice(vendors),
                      status, duration, "false"])
        if status == "ANSWERED":
            answered.setdefault(account_id, []).append(when)

    for row in targeting:
        if row[5] in ("VOICE",) or rng.random() < 0.5:
            base = datetime.fromisoformat(row[3]) + timedelta(hours=9)
            for _ in range(rng.choice([1, 1, 2, 3])):
                when = base + timedelta(days=rng.randint(0, 10), minutes=rng.randint(0, 600))
                if when < END:
                    add_call(row[1], when, row[2], "OUTBOUND")
    for _ in range(int(len(calls) * RATES["call_without_targeting"])):
        add_call(rng.choice(account_ids), w.rand_time(START, END), rng.choice(campaigns)[0],
                 "INBOUND" if rng.random() < 0.4 else "OUTBOUND")
    calls.sort(key=lambda r: (r[2], r[0]))

    # Digital events: a message funnel per SMS/WhatsApp targeting record
    digital = []
    for row in targeting:
        if row[5] not in ("SMS", "WHATSAPP") and rng.random() > 0.15:
            continue
        channel = row[5] if row[5] in ("SMS", "WHATSAPP") else rng.choice(["SMS", "WHATSAPP"])
        when = datetime.fromisoformat(row[3]) + timedelta(hours=rng.randint(8, 20), minutes=rng.randint(0, 59))
        template = f"SYN-TPL-{rng.randint(1, 12):02d}"
        steps = [("SENT", 1.0), ("DELIVERED", 0.9), ("READ", 0.65 if channel == "WHATSAPP" else 0.0),
                 ("CLICKED", 0.3), ("PAYMENT_CLICK", 0.35)]
        for event, p in steps:
            if rng.random() > p:
                if event == "DELIVERED":
                    digital.append([row[1], _ts(when), channel, "FAILED", template])
                if event != "READ":
                    break
                continue
            if when < END:
                digital.append([row[1], _ts(when), channel, event, template])
            when += timedelta(minutes=rng.randint(1, 240))
        if rng.random() < 0.05 and when < END:
            digital.append([row[1], _ts(when), channel, "REPLIED", template])
    digital.sort(key=lambda r: (r[1], r[0], r[3]))

    # Field visits
    visits, vid = [], 0
    for row in targeting:
        if row[5] == "FIELD" and rng.random() < 0.8:
            when = datetime.fromisoformat(row[3]) + timedelta(days=rng.randint(0, 7), hours=rng.randint(9, 19))
            if when >= END:
                continue
            vid += 1
            visits.append([f"SYN-VISIT-{vid:06d}", row[1], _ts(when), account_info[row[1]]["agent"],
                           rng.choice(["FIRST_VISIT", "FOLLOWUP", "NOTICE", "AFTER_HOURS"]),
                           rng.choices(["CONTACTED", "PTP", "PAID", "NOT_AVAILABLE", "REFUSED", "WRONG_ADDRESS"],
                                       weights=[30, 20, 10, 25, 10, 5])[0]])
    visits.sort(key=lambda r: (r[2], r[0]))

    # Payments: a monthly propensity, raised by recent targeting and answered calls
    target_days = {a: sorted(datetime.fromisoformat(r[3]) for r in rows) for a, rows in targets_by_account.items()}
    answered_days = {a: sorted(v) for a, v in answered.items()}

    def recent(days: dict[str, list[datetime]], account_id: str, when: datetime, window: int) -> bool:
        seq = days.get(account_id, [])
        i = bisect.bisect_right(seq, when)
        return i > 0 and (when - seq[i - 1]).days <= window

    payments, pid = [], 0
    months = [(2026, m) for m in range(1, 9)]
    for account_id in account_ids:
        info = account_info[account_id]
        if info["status"] in ("CLOSED", "PAID"):
            continue
        base = 0.16 if info["dpd"] < 30 else 0.11 if info["dpd"] < 90 else 0.06
        for year, month in months:
            start = datetime(year, month, 1)
            end = min(datetime(year, month + 1, 1) if month < 12 else datetime(year + 1, 1, 1), END)
            when = w.rand_time(start, end)
            p = base * MONTH_FACTOR[month] * ((end - start).days / 30.5)
            if recent(target_days, account_id, when, 30):
                p += 0.08
            if recent(answered_days, account_id, when, 14):
                p += 0.07
            if rng.random() >= p:
                continue
            pid += 1
            amount = max(500.0, info["outstanding"] * rng.uniform(0.04, 0.3))
            borrower = info["borrower"]
            r = rng.random()
            if r < RATES["payment_borrower_mismatch"]:
                borrower = rng.choice(borrowers)
            elif r < RATES["payment_borrower_mismatch"] + RATES["payment_borrower_missing"]:
                borrower = ""
            payments.append([f"SYN-PAYMENT-{pid:06d}", account_id, borrower, _ts(when), _money(amount),
                             rng.choices(["SUCCESS", "FAILED", "PENDING", "REVERSED"], weights=[82, 10, 4, 4])[0],
                             rng.choices(["UPI", "NACH", "CARD", "NETBANKING", "CASH"], weights=[45, 20, 12, 13, 10])[0],
                             rng.choice(vendors), f"SYN-REF-{pid:06d}"])
    payments.sort(key=lambda r: (r[3], r[0]))

    # Promises to pay from answered calls and PTP field outcomes
    success = {}
    for p in payments:
        if p[5] == "SUCCESS":
            success.setdefault(p[1], []).append(datetime.fromisoformat(p[3]))
    for seq in success.values():
        seq.sort()
    sources = [(c[1], datetime.fromisoformat(c[2]), c[3]) for c in calls if c[7] == "ANSWERED" and rng.random() < 0.3]
    sources += [(v[1], datetime.fromisoformat(v[2]), v[3]) for v in visits if v[5] == "PTP"]
    sources.sort()
    promises = []
    for n, (account_id, when, agent) in enumerate(sources, start=1):
        due = (when + timedelta(days=rng.randint(3, 15))).date()
        seq = success.get(account_id, [])
        i = bisect.bisect_left(seq, when)
        kept = i < len(seq) and seq[i].date() <= due + timedelta(days=2)
        if rng.random() < 0.05:
            status = "CANCELLED"
        elif kept:
            status = "KEPT"
        elif due >= END.date():
            status = "OPEN"
        else:
            status = "BROKEN"
        if status == "OPEN" and rng.random() < RATES["promise_maturity_anomaly"] * 10:
            status = "BROKEN"  # resolved before the promised date: an injected anomaly
        anomaly = status in ("KEPT", "BROKEN", "CANCELLED") and due >= END.date()
        promises.append([f"SYN-PTP-{n:06d}", account_id, _ts(when), agent,
                         _money(info_amount(account_info[account_id], rng)), due.isoformat(), status,
                         "true" if anomaly else "false"])

    attribution = _attribution(payments, targeting, calls, digital, visits)

    # Raw snapshots with injected exact duplicates and conflicting ids; golden keeps the first version.
    def corrupt(clean: list[list], amount_col: int | None) -> tuple[list[list], list[list], int]:
        raw = [list(r) for r in clean]
        dups = rng.sample(clean, k=int(len(clean) * RATES["exact_duplicates"]))
        raw += [list(r) for r in dups]
        conflicts = []
        for r in rng.sample(clean, k=int(len(clean) * RATES["conflicting_ids"])):
            c = list(r)
            if amount_col is not None:
                c[amount_col] = _money(float(c[amount_col]) * rng.uniform(1.1, 1.5))
            else:
                c[7] = "FAILED" if c[7] == "ANSWERED" else "ANSWERED"
            conflicts.append(c)
        raw += conflicts
        rng.shuffle(raw)
        return raw, conflicts, len(dups)

    raw_payments, conflict_payments, dup_payments = corrupt(payments, 4)
    raw_calls, conflict_calls, dup_calls = corrupt([c[:9] for c in calls], None)
    reconciliation = [
        ["accounts", len(accounts), len(accounts), 0, 0, len(accounts)],
        ["campaigns", len(campaigns), len(campaigns), 0, 0, len(campaigns)],
        ["targeting", len(targeting), len(targeting), 0, 0, len(targeting)],
        ["calls", len(raw_calls), len(raw_calls) - dup_calls, dup_calls, len(conflict_calls), len(calls)],
        ["payments", len(raw_payments), len(raw_payments) - dup_payments, dup_payments, len(conflict_payments), len(payments)],
        ["digital_events", len(digital), len(digital), 0, 0, len(digital)],
        ["field_visits", len(visits), len(visits), 0, 0, len(visits)],
        ["promises", len(promises), len(promises), 0, 0, len(promises)],
    ]
    borrower_rows = [[b, f"Demo Borrower {i:05d}", f"+00-0000-{i:06d}", f"borrower{i:05d}@example.invalid"]
                     for i, b in enumerate(borrowers, start=1)]
    agent_rows = [[a, f"Demo Agent {i:04d}", f"SYN-STAFF-{i:04d}"] for i, a in enumerate(agents, start=1)]
    return {
        "golden/dim_accounts.csv": accounts, "golden/dim_campaigns.csv": campaigns,
        "golden/golden_targeting.csv": targeting, "golden/golden_calls.csv": calls,
        "golden/golden_digital_events.csv": digital, "golden/golden_field_visits.csv": visits,
        "golden/golden_ptp.csv": promises, "feature/recovery_payment_base_v1.csv": payments,
        "attribution/attribution_results.csv": attribution, "control/reconciliation_log.csv": reconciliation,
        "raw_snapshot/payments.csv": raw_payments, "raw_snapshot/calls.csv": raw_calls,
        "quarantine/payments_conflicting_ids.csv": conflict_payments,
        "raw_snapshot/borrowers.csv": borrower_rows, "raw_snapshot/agents.csv": agent_rows,
    }


def info_amount(info: dict, rng: random.Random) -> float:
    return max(500.0, info["outstanding"] * rng.uniform(0.05, 0.25))


def _attribution(payments, targeting, calls, digital, visits) -> list[list]:
    """Two versioned rules: 30-day last targeting record, and 7-day first observed touch."""
    def index(rows, account_col, time_col, kind, parse):
        out: dict[str, list[tuple[datetime, str]]] = {}
        for r in rows:
            out.setdefault(r[account_col], []).append((parse(r[time_col]), kind(r)))
        for seq in out.values():
            seq.sort()
        return out

    by_target = index(targeting, 1, 3, lambda r: "CAMPAIGN", lambda s: datetime.fromisoformat(s))
    touches: dict[str, list[tuple[datetime, str]]] = {}
    for source in (index(calls, 1, 2, lambda r: "CALL", datetime.fromisoformat),
                   index([d for d in digital if d[3] in ("DELIVERED", "READ", "CLICKED")], 0, 1,
                         lambda r: r[2], datetime.fromisoformat),
                   index(visits, 1, 2, lambda r: "FIELD", datetime.fromisoformat)):
        for account_id, seq in source.items():
            touches.setdefault(account_id, []).extend(seq)
    for seq in touches.values():
        seq.sort()

    rows = []
    for p in payments:
        paid = datetime.fromisoformat(p[3])
        for version, days, seq, pick in (("campaign_attribution_v1", 30, by_target.get(p[1], []), -1),
                                         ("channel_conversion_v2", 7, touches.get(p[1], []), 0)):
            window = [t for t in seq if paid - timedelta(days=days) <= t[0] <= paid]
            if window:
                at, kind = window[pick]
                rows.append([version, kind, p[1], _ts(at), p[0], p[3], days, "ATTRIBUTED"])
            else:
                rows.append([version, "", p[1], "", p[0], p[3], days, "UNATTRIBUTED"])
    return rows


def _write_csv(path: Path, header: list[str], rows: list[list]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _documents(seed: int, n_accounts: int, counts: dict[str, int], recon: list[list]) -> dict[str, str]:
    rates = "\n".join(f"- {name.replace('_', ' ')}: {rate:.1%}" for name, rate in RATES.items())
    recon_md = "\n".join(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} |" for r in recon)
    readme = f"""# Collections Intelligence synthetic demonstration package

{DISCLAIMER}

## How it was made
Generated by `ai_copilot/collections_ai/synthetic.py` (version {GENERATOR_VERSION}) with seed {seed} and {n_accounts} accounts.
Every record is drawn from a seeded random number generator. No assignment record was read, copied, sampled or
transformed. Identifiers start with `SYN-`; emails use `example.invalid`; phone numbers use the invalid `+00` prefix.

## What it supports
The same file layout and columns as the analytical pipeline, so the governed metrics, read-only SQL, knowledge graph,
root cause analysis, data quality checks, reconciliation and natural-language questions all run on it.

## Injected data quality faults
These rates are generator settings chosen for demonstration:
{rates}

## Limitations
Relationships between activity and payment are simple rules written into the generator. Any pattern found in this
data reflects those rules, not collections behaviour. Do not use it to draw business conclusions.
"""
    dq = f"""# Data quality report (synthetic demonstration package)

{DISCLAIMER}

## Reconciliation
| source table | raw rows | clean rows | exact duplicates removed | quarantined rows | golden active rows |
|---|---|---|---|---|---|
{recon_md}

## Checks a reviewer can repeat
- Exact duplicate rows in raw payments and calls are removed before the golden layer.
- Conflicting payment ids keep the first version in the payment base; the other versions are in `quarantine/`.
- Some targeting records fall outside their campaign's start and end dates.
- A small share of payments cite a borrower_id that differs from the account's borrower_id, or none.
- Some promises are marked resolved before their promised date (`ptp_maturity_anomaly_flag`).
"""
    final = f"""# Synthetic package file guide

{DISCLAIMER}

| file | rows |
|---|---|
""" + "\n".join(f"| {path} | {n} |" for path, n in counts.items()) + "\n"
    return {"golden_docs/README.md": readme, "dq_report/Data_Quality_Report.md": dq, "docs/FINAL_README.md": final}


def generate_package(out_dir: Path, seed: int = DEFAULT_SEED, n_accounts: int = DEFAULT_ACCOUNTS) -> dict:
    """Write a complete synthetic package into an empty or previously generated folder. Returns the manifest."""
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not (out_dir / MANIFEST).exists():
        raise FileExistsError(f"{out_dir} contains files that are not a synthetic demo package; left untouched")
    if n_accounts < 200:
        raise ValueError("n_accounts must be at least 200 for every month and segment to have data")
    tables = _generate(seed, n_accounts)
    files = {}
    for path, header in FILES.items():
        digest = _write_csv(out_dir / path, header, tables[path])
        files[path] = {"rows": len(tables[path]), "sha256": digest}
    counts = {p: f["rows"] for p, f in files.items()}
    for path, text in _documents(seed, n_accounts, counts, tables["control/reconciliation_log.csv"]).items():
        target = out_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        files[path] = {"rows": None, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
    manifest = {"synthetic": True, "disclaimer": DISCLAIMER, "generator": "ai_copilot/collections_ai/synthetic.py",
                "generator_version": GENERATOR_VERSION, "seed": seed, "accounts": n_accounts,
                "window": [START.date().isoformat(), (END - timedelta(days=1)).date().isoformat()],
                "injected_quality_rates": RATES, "files": files}
    (out_dir / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    log.info("synthetic package written to %s", out_dir)
    return manifest


SAMPLE_ROWS = 8


def write_sample(release_dir: Path, sample_dir: Path, n: int = SAMPLE_ROWS) -> list[Path]:
    """Copy the header and first n rows of each generated table, for browsing without running anything."""
    written = []
    for path in FILES:
        lines = (Path(release_dir) / path).read_text(encoding="utf-8").splitlines(keepends=True)[: n + 1]
        target = Path(sample_dir) / path.replace("/", "__")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("".join(lines), encoding="utf-8", newline="")
        written.append(target)
    return written
