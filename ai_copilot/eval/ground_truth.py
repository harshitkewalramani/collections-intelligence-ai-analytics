"""Independent CSV/Decimal oracle. No DuckDB, metric registry or application calculations."""
from __future__ import annotations
import calendar
import csv
from decimal import Decimal
from pathlib import Path

METRICS = ("gross_recovery", "gross_recovery_per_day", "attributed_recovery", "recovery_rate",
           "targeted_accounts", "calls_made", "contacted_accounts", "contact_rate", "paying_accounts",
           "recovery_per_payer", "payment_success_rate", "payment_conversion",
           "gross_recovery_per_targeted_account", "cohort_recovery_per_targeted_account")
COUNTS = {"targeted_accounts", "calls_made", "contacted_accounts", "paying_accounts"}
RATIOS = {"recovery_rate", "contact_rate", "payment_success_rate", "payment_conversion"}
ACCOUNT_DIMENSIONS = {"loan_type", "risk_segment"}

class Oracle:
    def __init__(self, release: Path):
        self.release = release
        def read(path):
            with (release / path).open(newline="", encoding="utf-8-sig") as f:
                return list(csv.DictReader(f))
        self.payments = read("feature/recovery_payment_base_v1.csv")
        self.accounts = {r["account_id"]:r for r in read("golden/dim_accounts.csv")}
        self.targeting = read("golden/golden_targeting.csv")
        self.calls = read("golden/golden_calls.csv")
        self.attributed = {r["payment_id"] for r in read("attribution/attribution_results.csv")
                           if r["attribution_version"] == "campaign_attribution_v1" and r["attribution_status"] == "ATTRIBUTED"}

    def values(self, month: str, filters: dict | None = None) -> dict[str,float]:
        return self._compute(month, filters)[0]

    def denominators(self, month: str, filters: dict | None = None) -> dict[str,float]:
        """Denominator of each ratio or per-unit metric, for checking the population an answer used."""
        return self._compute(month, filters)[1]

    def _compute(self, month: str, filters: dict | None = None) -> tuple[dict[str,float], dict[str,float]]:
        filters = filters or {}
        def matches(row):
            account = self.accounts.get(row.get("account_id"), {})
            return all(row.get(k, account.get(k)) == v for k,v in filters.items())
        payments = [r for r in self.payments if r["event_at"].startswith(month) and matches(r)]
        success = [r for r in payments if r["payment_status"] == "SUCCESS"]
        targets = {r["account_id"] for r in self.targeting if r["target_date"].startswith(month) and matches(r)}
        calls = [r for r in self.calls if r["event_at"].startswith(month) and matches(r)]
        answered = [r for r in calls if r["call_status"] == "ANSWERED"]
        payers = {r["account_id"] for r in success}
        amount = sum((Decimal(r["amount"]) for r in success), Decimal(0))
        outstanding = sum((Decimal(r["outstanding_amount"]) for r in self.accounts.values() if int(r["dpd"])>0), Decimal(0))
        def ratio(n,d): return float(n/d) if d else None
        days = calendar.monthrange(*map(int,month.split("-")))[1]
        denominators = {"gross_recovery_per_day":days, "recovery_rate":float(outstanding), "contact_rate":len(calls),
                        "recovery_per_payer":len(payers), "payment_success_rate":len(payments),
                        "payment_conversion":len(targets), "gross_recovery_per_targeted_account":len(targets),
                        "cohort_recovery_per_targeted_account":len(targets)}
        return {"gross_recovery":float(amount), "gross_recovery_per_day":ratio(amount,calendar.monthrange(*map(int,month.split("-")))[1]),
                "attributed_recovery":float(sum((Decimal(r["amount"]) for r in success if r["payment_id"] in self.attributed),Decimal(0))),
                "recovery_rate":ratio(amount,outstanding), "targeted_accounts":len(targets), "calls_made":len(calls),
                "contacted_accounts":len({r["account_id"] for r in answered}), "contact_rate":ratio(len(answered),len(calls)),
                "paying_accounts":len(payers), "recovery_per_payer":ratio(amount,len(payers)),
                "payment_success_rate":ratio(len(success),len(payments)), "payment_conversion":ratio(len(targets & payers),len(targets)),
                "gross_recovery_per_targeted_account":ratio(amount,len(targets)),
                "cohort_recovery_per_targeted_account":ratio(sum((Decimal(r["amount"]) for r in success if r["account_id"] in targets),Decimal(0)),len(targets))}, denominators

    def expected(self, case: dict) -> list[dict]:
        spec = case.get("expect")
        if not spec: return []
        metric = spec["metric"]
        if case["kind"] == "root_cause":
            before,after = [self.values(m) for m in spec["months"]]
            return [{"value":after[k]/before[k]-1,"type":"percent"} for k in ("gross_recovery","gross_recovery_per_day")]
        if case["kind"] == "comparison":
            a,b = [self.values(m)[metric] for m in spec["months"]]
            return [{"value":a,"type":"count" if metric in COUNTS else "ratio" if metric in RATIOS else "money"},
                    {"value":b,"type":"count" if metric in COUNTS else "ratio" if metric in RATIOS else "money"},
                    {"value":b/a-1,"type":"percent"}]
        kind = "count" if metric in COUNTS else "ratio" if metric in RATIOS else "money"
        if case["kind"] == "breakdown":
            dimension = spec["dimension"]
            if dimension not in ACCOUNT_DIMENSIONS:
                raise ValueError(f"oracle breakdowns support account dimensions only: {sorted(ACCOUNT_DIMENSIONS)}")
            segments = sorted({a[dimension] for a in self.accounts.values()})
            out = []
            for segment in segments:
                value = self.values(spec["month"], {dimension: segment})[metric]
                if value:  # a segment with no activity is absent from a grouped result
                    out.append({"value":value,"type":kind,"segment":segment,"dimension":dimension})
            return out
        filters = spec.get("filters")
        entry = {"value":self.values(spec["month"],filters)[metric],"type":kind}
        denominator = self.denominators(spec["month"],filters).get(metric)
        if denominator is not None:
            entry["denominator"] = denominator
        return [entry]
