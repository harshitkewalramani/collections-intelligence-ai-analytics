"""Executable semantic metric layer."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import duckdb
import yaml

from . import config, sqlsafe

REQUIRED_FIELDS = ("name", "description", "technical_definition", "formula", "numerator", "denominator",
                   "grain", "sources", "dimension_set", "time_requirements", "attribution", "includes",
                   "excludes", "unit", "synonyms", "limitations", "validation", "sql")
DATA_START = dt.date(2026, 1, 1)
DATA_END = dt.date(2026, 8, 9)  # exclusive; last payment is 2026-08-08


class MetricError(ValueError):
    pass


@dataclass(frozen=True)
class Period:
    start: dt.date
    end: dt.date  # exclusive
    label: str

    @property
    def days(self) -> int:
        return (self.end - self.start).days

    @classmethod
    def month(cls, year: int, month: int) -> "Period":
        start = dt.date(year, month, 1)
        end = dt.date(year + month // 12, month % 12 + 1, 1)
        return cls(start, end, start.strftime("%b %Y"))

    @classmethod
    def full(cls) -> "Period":
        return cls(DATA_START, DATA_END, "1 Jan to 8 Aug 2026")

    @property
    def warning(self) -> str | None:
        if self.start < DATA_START or self.end > DATA_END:
            return f"{self.label} is not fully covered; data runs 1 Jan to 8 Aug 2026."
        return None


def _normalise(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "


class Registry:
    def __init__(self, path: Path = config.METRICS_PATH) -> None:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.metrics: dict[str, dict[str, Any]] = raw["metrics"]
        self.dimensions: dict[str, dict[str, dict[str, str]]] = raw["dimensions"]
        self.ambiguous: dict[str, list[str]] = raw["ambiguous_terms"]
        self.unsupported: dict[str, dict[str, Any]] = raw["unsupported"]
        for metric_id, metric in self.metrics.items():
            missing = [f for f in REQUIRED_FIELDS if f not in metric]
            if missing:
                raise MetricError(f"{metric_id} is missing {missing}")

    def get(self, metric_id: str) -> dict[str, Any]:
        if metric_id not in self.metrics:
            raise MetricError(f"Unknown metric '{metric_id}'. Available: {', '.join(self.metrics)}")
        return self.metrics[metric_id]

    def supported_dimensions(self, metric_id: str) -> list[str]:
        dimension_set = self.get(metric_id)["dimension_set"]
        return list(self.dimensions[dimension_set]) if dimension_set else []

    def resolve(self, text: str) -> tuple[list[str], dict[str, list[str]]]:
        """Return (metric ids named in the text, ambiguous term -> candidates). Longest phrase wins."""
        remaining = _normalise(text)
        found: list[str] = []
        # Optional intent patterns (regular expressions over normalised text) catch paraphrases that
        # no fixed synonym covers, e.g. "share of payment attempts that succeeded". They run first and
        # consume the matched words so a shorter synonym inside them cannot also match.
        for metric_id, m in self.metrics.items():
            for pattern in m.get("patterns", []):
                match = re.search(pattern, remaining)
                if match:
                    remaining = remaining[:match.start()] + " | " + remaining[match.end():]
                    if metric_id not in found:
                        found.append(metric_id)
        phrases: list[tuple[str, str | None]] = [
            (s, metric_id) for metric_id, m in self.metrics.items() for s in m["synonyms"]]
        phrases += [(term, None) for term in self.ambiguous]
        ambiguous: dict[str, list[str]] = {}
        for phrase, metric_id in sorted(phrases, key=lambda p: -len(p[0])):
            needle = _normalise(phrase)
            if needle not in remaining:
                continue
            remaining = remaining.replace(needle, " | ")
            if metric_id is None:
                ambiguous[phrase] = self.ambiguous[phrase]
            elif metric_id not in found:
                found.append(metric_id)
        return found, ambiguous

    def unsupported_reason(self, text: str) -> str | None:
        lowered = text.lower()
        for entry in self.unsupported.values():
            if any(re.search(rf"\b{re.escape(t)}\b", lowered) for t in entry["terms"]):
                return entry["reason"]
        return None

    def build_sql(self, metric_id: str, group_by: str | None = None) -> str:
        metric = self.get(metric_id)
        select_dim, joins, group = "", "", ""
        if group_by:
            if group_by not in self.supported_dimensions(metric_id):
                raise MetricError(f"{metric_id} cannot be grouped by '{group_by}'. "
                                  f"Supported: {self.supported_dimensions(metric_id) or 'none'}")
            dim = self.dimensions[metric["dimension_set"]][group_by]
            select_dim = f"{dim['expr']} AS {group_by},"
            joins = dim.get("join", "")
            group = "GROUP BY 1 ORDER BY 1"
        sql = metric["sql"].replace("{select_dim}", select_dim).replace("{joins}", joins)
        return sql.replace("{group_by}", group).strip()

    def calculate(self, con: duckdb.DuckDBPyConnection, metric_id: str, period: Period,
                  group_by: str | None = None) -> sqlsafe.QueryResult:
        sql = self.build_sql(metric_id, group_by)
        return sqlsafe.execute(con, sql, {"start": period.start, "end": period.end})

    def value(self, con: duckdb.DuckDBPyConnection, metric_id: str, period: Period) -> float | None:
        result = self.calculate(con, metric_id, period)
        raw = result.records()[0]["value"] if result.rows else None
        return None if raw is None else float(raw)


def display_sql(result: sqlsafe.QueryResult) -> str:
    """The executed statement with parameter values shown inline (display only)."""
    sql = result.sql
    for key, value in result.params.items():
        sql = re.sub(rf"\${key}\b", f"DATE '{value}'", sql)
    return sql


def format_value(value: float | None, unit: str) -> str:
    if value is None:
        return "no data"
    if unit == "ratio":
        return f"{value:.2%}"
    if unit.startswith("INR"):
        suffix = unit[3:]
        if abs(value) >= 1e7:
            return f"₹{value / 1e7:,.2f} crore{suffix}"
        if abs(value) >= 1e5:
            return f"₹{value / 1e5:,.2f} lakh{suffix}"
        return f"₹{value:,.0f}{suffix}"
    return f"{value:,.0f} {unit}"


@lru_cache(maxsize=1)
def registry() -> Registry:
    return Registry()
