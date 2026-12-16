"""NetworkX business knowledge graph.

The account_id is the only trusted spine. borrower_id and agent_id appear as *recorded identifiers*:
they are never merged into a person, and disagreements are kept as explicit edges.
No edge claims that a campaign caused a payment.
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import Any

import duckdb
import networkx as nx

from . import semantic

log = logging.getLogger(__name__)

# relationship -> (source node type, target node type, meaning). This is the ontology.
RELATIONSHIPS: dict[str, tuple[str, str, str]] = {
    "TARGETED_IN": ("Account", "Campaign", "Account has targeting records for the campaign."),
    "CALLED_UNDER": ("Account", "Campaign", "Call records for the account carry this campaign_id."),
    "CALLED_BY": ("Account", "AgentId", "Calls recorded under this unresolved agent identifier."),
    "MADE_PAYMENT": ("Account", "Payment", "Payment recorded against the account."),
    "RECORDED_BORROWER": ("Account", "BorrowerId", "borrower_id written on the account record."),
    "PAYMENT_CITES_BORROWER": ("Payment", "BorrowerId", "borrower_id written on the payment record."),
    "HAS_LOAN_TYPE": ("Account", "LoanType", "Product of the account."),
    "PAID_IN": ("Payment", "Month", "Calendar month of the payment."),
    "ATTRIBUTED_UNDER": ("Payment", "AttributionRule", "Payment matched by a versioned attribution rule."),
    "COMPUTED_FROM": ("Metric", "Table", "Metric lineage to analytical table."),
    "DERIVED_FROM": ("Table", "SourceFile", "Analytical table lineage to release file."),
    "AFFECTS": ("DataQualityIssue", "Table", "Known issue that limits use of the table."),
}
NODE_TYPES = sorted({t for s, d, _ in RELATIONSHIPS.values() for t in (s, d)})

DATA_QUALITY_ISSUES: dict[str, tuple[str, list[str]]] = {
    "borrower_id_unreliable": ("Payment borrower_id disagrees with the account's borrower_id.", ["payments", "accounts"]),
    "agent_id_unresolved": ("Agent labels are not independently verified employee identities.", ["calls", "field_visits", "promises"]),
    "targeting_outside_campaign_window": ("Targeting dates fall outside the campaign's start and end.", ["targeting", "campaigns"]),
    "call_campaign_mismatch": ("Some calls lack a targeting record for the same account and campaign.", ["calls", "targeting"]),
    "ptp_maturity_anomaly": ("Promises marked kept, broken or cancelled before their promised date.", ["promises"]),
    "attribution_is_targeting_based": ("Campaign attribution uses targeting records, not observed contact.", ["attribution"]),
}


def node(kind: str, key: str) -> str:
    return f"{kind}:{key}"


def build_graph(con: duckdb.DuckDBPyConnection, registry: semantic.Registry | None = None) -> nx.MultiDiGraph:
    from . import data

    registry = registry or semantic.registry()
    g = nx.MultiDiGraph()

    def add_nodes(kind: str, rows: list[tuple], props: tuple[str, ...]) -> None:
        g.add_nodes_from((node(kind, r[0]), {"kind": kind, "key": r[0], **dict(zip(props, r[1:]))}) for r in rows)

    def add_edges(rel: str, rows: list[tuple], props: tuple[str, ...] = ()) -> None:
        src, dst, _ = RELATIONSHIPS[rel]
        for a, b, *values in rows:
            if a is None or b is None:
                continue
            u, v = node(src, a), node(dst, b)
            for n, kind, key in ((u, src, a), (v, dst, b)):
                if n not in g:
                    g.add_node(n, kind=kind, key=key)
            g.add_edge(u, v, key=rel, rel=rel, **dict(zip(props, values)))

    q = lambda sql: con.execute(sql).fetchall()  # noqa: E731  (static internal SQL only)

    add_nodes("Account", q("SELECT account_id, loan_type, risk_segment, status, dpd, CAST(outstanding_amount AS DOUBLE) FROM accounts"),
              ("loan_type", "risk_segment", "status", "dpd", "outstanding_amount"))
    add_nodes("Campaign", q("SELECT campaign_id, campaign_name, channel, strategy_version, CAST(start_at AS VARCHAR), CAST(end_at AS VARCHAR) FROM campaigns"),
              ("name", "channel", "strategy_version", "start_at", "end_at"))
    add_nodes("Payment", q("SELECT payment_id, CAST(amount AS DOUBLE), payment_status, CAST(event_at AS VARCHAR) FROM payments"),
              ("amount", "status", "event_at"))

    add_edges("RECORDED_BORROWER", q("SELECT account_id, borrower_id FROM accounts"))
    add_edges("HAS_LOAN_TYPE", q("SELECT account_id, loan_type FROM accounts"))
    add_edges("TARGETED_IN", q("""SELECT account_id, campaign_id, COUNT(*), CAST(MIN(target_date) AS VARCHAR),
        CAST(MAX(target_date) AS VARCHAR) FROM targeting GROUP BY 1, 2"""), ("records", "first", "last"))
    add_edges("CALLED_UNDER", q("""SELECT account_id, campaign_id, COUNT(*), COUNT(*) FILTER (WHERE call_status='ANSWERED')
        FROM calls GROUP BY 1, 2"""), ("calls", "answered"))
    add_edges("CALLED_BY", q("""SELECT account_id, agent_id, COUNT(*), COUNT(*) FILTER (WHERE call_status='ANSWERED')
        FROM calls GROUP BY 1, 2"""), ("calls", "answered"))
    add_edges("MADE_PAYMENT", q("SELECT account_id, payment_id FROM payments"))
    add_edges("PAYMENT_CITES_BORROWER", q("SELECT payment_id, borrower_id FROM payments"))
    add_edges("PAID_IN", q("SELECT payment_id, strftime(event_at, '%Y-%m') FROM payments"))
    add_edges("ATTRIBUTED_UNDER", q("""SELECT DISTINCT payment_id, attribution_version FROM attribution
        WHERE attribution_status='ATTRIBUTED' AND payment_id IS NOT NULL"""))

    for metric_id, metric in registry.metrics.items():
        g.add_node(node("Metric", metric_id), kind="Metric", key=metric_id, name=metric["name"])
        add_edges("COMPUTED_FROM", [(metric_id, t) for t in metric["sources"]])
    add_edges("DERIVED_FROM", [(table, source) for table, (source, _) in data.TABLES.items()])
    for issue, (description, tables) in DATA_QUALITY_ISSUES.items():
        g.add_node(node("DataQualityIssue", issue), kind="DataQualityIssue", key=issue, description=description)
        add_edges("AFFECTS", [(issue, t) for t in tables])

    log.info("graph built: %s nodes, %s edges", g.number_of_nodes(), g.number_of_edges())
    return g


def statistics(g: nx.MultiDiGraph) -> dict[str, dict[str, int]]:
    return {
        "nodes": dict(sorted(Counter(d["kind"] for _, d in g.nodes(data=True)).items())),
        "edges": dict(sorted(Counter(d["rel"] for *_, d in g.edges(data=True)).items())),
    }


def validate(g: nx.MultiDiGraph) -> list[str]:
    """Return ontology violations (empty means valid)."""
    problems: list[str] = []
    for u, v, d in g.edges(data=True):
        src, dst, _ = RELATIONSHIPS.get(d["rel"], (None, None, None))
        if g.nodes[u].get("kind") != src or g.nodes[v].get("kind") != dst:
            problems.append(f"{d['rel']}: {u} -> {v}")
    for n, d in g.nodes(data=True):
        if d.get("kind") not in NODE_TYPES:
            problems.append(f"unknown node type: {n}")
    return problems


def identifier_conflicts(g: nx.MultiDiGraph) -> dict[str, int]:
    """Payments whose borrower_id differs from the one recorded on their account."""
    account_borrower = {u: v for u, v, d in g.edges(data=True) if d["rel"] == "RECORDED_BORROWER"}
    cited = {u: v for u, v, d in g.edges(data=True) if d["rel"] == "PAYMENT_CITES_BORROWER"}
    total = conflicting = unverifiable = 0
    for account, payment, d in g.edges(data=True):
        if d["rel"] != "MADE_PAYMENT":
            continue
        total += 1
        own, other = account_borrower.get(account), cited.get(payment)
        if own is None or other is None:
            unverifiable += 1
        else:
            conflicting += own != other
    return {"payments": total, "conflicting_borrower_id": conflicting,
            "no_borrower_id_to_compare": unverifiable}


def account_profile(g: nx.MultiDiGraph, account_id: str) -> dict[str, Any]:
    """Campaigns, agent identifiers, payments and identifier conflicts around one account."""
    n = node("Account", account_id.upper())
    if n not in g:
        raise KeyError(f"Account {account_id} is not in the graph.")
    out: dict[str, list] = {}
    for _, v, d in g.out_edges(n, data=True):
        out.setdefault(d["rel"], []).append((v, d))
    own = out.get("RECORDED_BORROWER", [(None, {})])[0][0]
    payments = []
    for v, _ in out.get("MADE_PAYMENT", []):
        cited = [t for _, t, e in g.out_edges(v, data=True) if e["rel"] == "PAYMENT_CITES_BORROWER"]
        rules = [g.nodes[t]["key"] for _, t, e in g.out_edges(v, data=True) if e["rel"] == "ATTRIBUTED_UNDER"]
        payments.append({"payment_id": g.nodes[v]["key"], "amount": g.nodes[v]["amount"],
                         "status": g.nodes[v]["status"], "event_at": g.nodes[v]["event_at"],
                         "borrower_id_conflict": bool(own and cited and cited[0] != own), "attributed_under": rules})
    return {
        "account_id": g.nodes[n]["key"],
        "properties": {k: g.nodes[n].get(k) for k in ("loan_type", "risk_segment", "status", "dpd")},
        "targeted_campaigns": sorted(g.nodes[v]["key"] for v, _ in out.get("TARGETED_IN", [])),
        "call_campaigns": sorted(g.nodes[v]["key"] for v, _ in out.get("CALLED_UNDER", [])),
        "agent_ids": {g.nodes[v]["key"]: d["calls"] for v, d in out.get("CALLED_BY", [])},
        "payments": sorted(payments, key=lambda p: p["event_at"]),
    }


def accounts_with_most_agents(g: nx.MultiDiGraph, limit: int = 10) -> list[dict[str, Any]]:
    counts = Counter(u for u, _, d in g.edges(data=True) if d["rel"] == "CALLED_BY")
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [{"account_id": g.nodes[n]["key"], "distinct_agent_ids": c} for n, c in ranked]


def multi_agent_accounts(g: nx.MultiDiGraph) -> dict[str, int]:
    counts = Counter(u for u, _, d in g.edges(data=True) if d["rel"] == "CALLED_BY")
    return {"accounts_with_agent_id": len(counts), "called_under_multiple_agent_ids": sum(c > 1 for c in counts.values())}


def campaign_profile(g: nx.MultiDiGraph, campaign_id: str) -> dict[str, Any]:
    n = node("Campaign", campaign_id.upper())
    if n not in g:
        raise KeyError(f"Campaign {campaign_id} is not in the graph.")
    targeted = {u for u, _, d in g.in_edges(n, data=True) if d["rel"] == "TARGETED_IN"}
    called = {u for u, _, d in g.in_edges(n, data=True) if d["rel"] == "CALLED_UNDER"}
    return {"campaign_id": g.nodes[n]["key"],
            "properties": {k: g.nodes[n].get(k) for k in ("name", "channel", "strategy_version", "start_at", "end_at")},
            "targeted_accounts": len(targeted), "called_accounts": len(called),
            "targeted_and_called": len(targeted & called)}


def campaign_call_match(g: nx.MultiDiGraph) -> dict[str, int]:
    """How often a (account, campaign) seen on calls also exists in targeting."""
    targeted = {(u, v) for u, v, d in g.edges(data=True) if d["rel"] == "TARGETED_IN"}
    called = {(u, v): d["calls"] for u, v, d in g.edges(data=True) if d["rel"] == "CALLED_UNDER"}
    return {"calls": sum(called.values()), "calls_matching_targeting": sum(c for k, c in called.items() if k in targeted)}


def metric_lineage(g: nx.MultiDiGraph, metric_id: str) -> dict[str, Any]:
    n = node("Metric", metric_id)
    if n not in g:
        raise KeyError(f"Metric {metric_id} is not in the graph.")
    tables = [v for _, v, d in g.out_edges(n, data=True) if d["rel"] == "COMPUTED_FROM"]
    lineage = []
    for t in tables:
        lineage.append({
            "table": g.nodes[t]["key"],
            "source_files": [g.nodes[v]["key"] for _, v, d in g.out_edges(t, data=True) if d["rel"] == "DERIVED_FROM"],
            "known_issues": [g.nodes[u]["key"] for u, _, d in g.in_edges(t, data=True) if d["rel"] == "AFFECTS"],
        })
    return {"metric": metric_id, "lineage": lineage}


def subgraph(g: nx.MultiDiGraph, center: str, max_nodes: int = 60,
             relationships: set[str] | None = None) -> nx.MultiDiGraph:
    """Breadth-first neighbourhood (both directions), capped for visualisation."""
    if center not in g:
        raise KeyError(f"{center} is not in the graph.")
    keep, frontier = {center}, [center]
    while frontier and len(keep) < max_nodes:
        current = frontier.pop(0)
        edges = list(g.out_edges(current, data=True)) + list(g.in_edges(current, data=True))
        for u, v, d in edges:
            other = v if u == current else u
            if relationships and d["rel"] not in relationships:
                continue
            if other not in keep and len(keep) < max_nodes:
                keep.add(other)
                frontier.append(other)
    sub = g.subgraph(keep).copy()
    if relationships:
        sub.remove_edges_from([(u, v, k) for u, v, k, d in sub.edges(keys=True, data=True)
                               if d["rel"] not in relationships])
    return sub
