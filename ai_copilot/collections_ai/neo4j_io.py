"""Local Neo4j import and bounded, parameterized read queries over the NetworkX ontology.

The optional neo4j driver is imported only on connection. Use separate admin and reader
credentials. Entity identifiers and financial properties stay on the local machine.
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import networkx as nx

from . import config, graph

QUERIES = {
    "statistics": "MATCH (n:CollectionsEntity) RETURN n.kind AS kind, count(*) AS count ORDER BY kind LIMIT 30",
    "relationships": "MATCH (:CollectionsEntity)-[r]->(:CollectionsEntity) RETURN type(r) AS relationship, count(*) AS count ORDER BY relationship LIMIT 30",
    "metric_lineage": "MATCH (m:CollectionsEntity:Metric {id: $id})-[:COMPUTED_FROM]->(t:CollectionsEntity:Table)-[:DERIVED_FROM]->(s:CollectionsEntity:SourceFile) RETURN t.key AS table, s.key AS source LIMIT 50",
    "campaign_accounts": "MATCH (a:CollectionsEntity:Account)-[:TARGETED_IN]->(c:CollectionsEntity:Campaign {id: $id}) RETURN count(DISTINCT a) AS targeted_accounts",
    "account_payments": "MATCH (a:CollectionsEntity:Account {id: $id})-[:MADE_PAYMENT]->(p:CollectionsEntity:Payment) RETURN p.status AS status, count(*) AS payments, sum(p.amount) AS amount",
}


def connect(uri: str, user: str, password: str) -> Any:
    parsed = urlparse(uri)
    if parsed.scheme not in {"bolt", "neo4j"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Only a local Neo4j server is supported for local records.")
    from neo4j import GraphDatabase

    return GraphDatabase.driver(uri, auth=(user, password), connection_timeout=10)


def configured_driver() -> Any:
    """Load local credentials without returning them to a tool caller."""
    config.load_env_file()
    path = config.REPO_DIR / ".local/neo4j_runtime.json"
    settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    password = os.getenv("NEO4J_PASSWORD") or settings.get("password")
    if not password:
        raise ValueError("Local Neo4j credentials are not configured")
    return connect(os.getenv("NEO4J_URI") or settings.get("uri", "bolt://localhost:17687"),
                   os.getenv("NEO4J_USER") or settings.get("user", "neo4j"), password)


def export_graph(g: nx.MultiDiGraph, path: Path) -> None:
    """Local-only export. Store under ignored ai_copilot/build or data."""
    errors = graph.validate(g)
    if errors:
        raise ValueError(f"Graph ontology validation failed ({len(errors)} violations)")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for identifier, props in g.nodes(data=True):
            handle.write(json.dumps({"type": "node", "id": identifier, "properties": props}) + "\n")
        for source, target, key, props in g.edges(keys=True, data=True):
            handle.write(json.dumps({"type": "edge", "source": source, "target": target,
                                     "key": key, "properties": props}) + "\n")


def read_export(path: Path) -> nx.MultiDiGraph:
    """Restore a local JSONL export and verify its ontology before import."""
    restored = nx.MultiDiGraph()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row["type"] == "node":
                restored.add_node(row["id"], **row["properties"])
            elif row["type"] == "edge":
                restored.add_edge(row["source"], row["target"], key=row["key"], **row["properties"])
            else:
                raise ValueError("Unknown graph export record type")
    if graph.validate(restored):
        raise ValueError("Export violates the graph ontology")
    return restored


def load_graph(driver: Any, g: nx.MultiDiGraph, database: str = "neo4j", batch_size: int = 1000,
               replace: bool = True) -> dict:
    """Atomically replace this application's complete snapshot; merge mode is explicitly additive.

    Only CollectionsEntity nodes/relationships are managed. Foreign relationships attached to
    obsolete owned nodes cause DELETE to fail and the whole transaction to roll back.
    Schema constraint creation is separate; all snapshot data changes share one transaction.
    """
    if not 1 <= batch_size <= 10000:
        raise ValueError("batch_size must be between 1 and 10000")
    if graph.validate(g):
        raise ValueError("Graph violates ontology")
    token = uuid.uuid4().hex
    nodes = {kind: [{"id":n,"props":dict(d)} for n,d in g.nodes(data=True) if d["kind"]==kind]
             for kind in graph.NODE_TYPES}
    edges = {rel: [{"source":u,"target":v,"props":dict(d)} for u,v,d in g.edges(data=True) if d["rel"]==rel]
             for rel in graph.RELATIONSHIPS}

    def write(tx):
        for kind, rows in nodes.items():
            for start in range(0,len(rows),batch_size):
                tx.run(f"UNWIND $rows AS row MERGE (n:CollectionsEntity:{kind} {{id:row.id}}) "
                       "SET n = row.props SET n.id = row.id, n._snapshot = $token",
                       rows=rows[start:start+batch_size],token=token).consume()
        for rel, rows in edges.items():
            for start in range(0,len(rows),batch_size):
                tx.run("UNWIND $rows AS row MATCH (a:CollectionsEntity {id:row.source}), "
                       "(b:CollectionsEntity {id:row.target}) "
                       f"MERGE (a)-[r:{rel}]->(b) SET r = row.props SET r._snapshot = $token",
                       rows=rows[start:start+batch_size],token=token).consume()
        if replace:
            tx.run("MATCH (:CollectionsEntity)-[r]->(:CollectionsEntity) "
                   "WHERE r._snapshot IS NULL OR r._snapshot <> $token DELETE r",token=token).consume()
            tx.run("MATCH (n:CollectionsEntity) WHERE n._snapshot IS NULL OR n._snapshot <> $token DELETE n",
                   token=token).consume()

    with driver.session(database=database) as session:
        session.run("CREATE CONSTRAINT collections_entity_id IF NOT EXISTS "
                    "FOR (n:CollectionsEntity) REQUIRE n.id IS UNIQUE").consume()
        session.execute_write(write)
    return {"nodes":g.number_of_nodes(), "edges":g.number_of_edges(), "mode":"replace" if replace else "merge"}


def read_query(driver: Any, query: str, key: str = "", database: str = "neo4j") -> list[dict]:
    """Only named static templates run. Generated Cypher text is rejected."""
    if query not in QUERIES:
        raise ValueError(f"Unknown graph query. Choose {tuple(QUERIES)}")
    from neo4j import Query

    with driver.session(database=database, default_access_mode="READ") as session:
        return [dict(row) for row in session.run(Query(QUERIES[query], timeout=15), id=key)]


def consistency(driver: Any, g: nx.MultiDiGraph, database: str = "neo4j") -> dict:
    actual_nodes = {r["kind"]: r["count"] for r in read_query(driver, "statistics", database=database)}
    actual_edges = {r["relationship"]: r["count"] for r in read_query(driver, "relationships", database=database)}
    expected = graph.statistics(g)
    return {"matches": actual_nodes == expected["nodes"] and actual_edges == expected["edges"],
            "nodes": actual_nodes, "edges": actual_edges, "expected": expected}
