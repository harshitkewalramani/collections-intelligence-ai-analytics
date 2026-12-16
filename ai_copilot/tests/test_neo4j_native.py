"""Neo4j tests: offline checks of the Cypher contract plus opt-in native tests.

The native tests run only against a dedicated test server on port 17687, enabled with
COLLECTIONS_NATIVE_NEO4J_TEST=1 (see docs/INTEGRATION_SETUP.md). They own the
CollectionsEntity namespace and the IsolationProbe / ForeignTestEntity labels in that
test database. Results from the offline checks are never reported as native results.
"""
from __future__ import annotations

import os

import networkx as nx
import pytest

from collections_ai import graph, neo4j_io

NATIVE = os.getenv("COLLECTIONS_NATIVE_NEO4J_TEST") == "1"
native = pytest.mark.skipif(not NATIVE, reason="Dedicated native Neo4j test instance/credentials not enabled")


def lineage_snapshot(with_payment_2: bool = True) -> nx.MultiDiGraph:
    g = nx.MultiDiGraph()
    nodes = {
        "Metric:recovery_rate": ("Metric", "recovery_rate", {}),
        "Table:payments": ("Table", "payments", {}),
        "SourceFile:raw_snapshot/payments.csv": ("SourceFile", "raw_snapshot/payments.csv", {}),
        "Account:SYN-A1": ("Account", "SYN-A1", {}),
        "Account:SYN-A2": ("Account", "SYN-A2", {}),
        "Campaign:SYN-C1": ("Campaign", "SYN-C1", {}),
        "Payment:SYN-P1": ("Payment", "SYN-P1", {"amount": 100.0, "status": "SUCCESS"}),
    }
    if with_payment_2:
        nodes["Payment:SYN-P2"] = ("Payment", "SYN-P2", {"amount": 50.0, "status": "FAILED"})
    for identifier, (kind, key, props) in nodes.items():
        g.add_node(identifier, kind=kind, key=key, **props)
    edges = [("Metric:recovery_rate", "Table:payments", "COMPUTED_FROM"),
             ("Table:payments", "SourceFile:raw_snapshot/payments.csv", "DERIVED_FROM"),
             ("Account:SYN-A1", "Campaign:SYN-C1", "TARGETED_IN"),
             ("Account:SYN-A1", "Payment:SYN-P1", "MADE_PAYMENT")]
    if with_payment_2:
        edges += [("Account:SYN-A2", "Campaign:SYN-C1", "TARGETED_IN"),
                  ("Account:SYN-A1", "Payment:SYN-P2", "MADE_PAYMENT")]
    for u, v, rel in edges:
        g.add_edge(u, v, key=rel, rel=rel)
    assert not graph.validate(g)
    return g


# ---------- offline contract checks (no server) ----------

class Recorder:
    def __init__(self, fail_on: str | None = None):
        self.statements: list[tuple[str, dict]] = []
        self.fail_on = fail_on

    def session(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, statement, **params):
        self.statements.append((statement, params))
        if self.fail_on and self.fail_on in statement:
            raise RuntimeError("simulated server error")

        class R:
            def consume(self):
                return None
        return R()

    def execute_write(self, callback):
        return callback(self)


def test_identifiers_and_properties_are_parameters_not_cypher_text():
    rec = Recorder()
    neo4j_io.load_graph(rec, lineage_snapshot())
    text = " ".join(s for s, _ in rec.statements)
    assert "SYN-A1" not in text and "SYN-P1" not in text and "100.0" not in text
    assert all("CollectionsEntity" in s for s, _ in rec.statements)
    assert not any("DETACH" in s for s, _ in rec.statements)
    labels = {lbl for lbl in graph.NODE_TYPES} | set(graph.RELATIONSHIPS)
    for statement, _ in rec.statements:
        for token in statement.replace("{", " ").replace("}", " ").replace(":", " ").replace("]", " ").split():
            if token[:1].isupper() and token.isidentifier() and token not in {"UNWIND", "AS", "MERGE", "SET", "MATCH", "WHERE", "IS", "NULL", "OR", "DELETE", "CREATE", "CONSTRAINT", "IF", "NOT", "EXISTS", "FOR", "REQUIRE", "UNIQUE", "CollectionsEntity"}:
                assert token in labels, token


def test_failure_inside_write_propagates_so_the_transaction_can_roll_back():
    rec = Recorder(fail_on="DELETE n")
    with pytest.raises(RuntimeError):
        neo4j_io.load_graph(rec, lineage_snapshot())


def test_read_query_rejects_generated_cypher_and_remote_hosts():
    with pytest.raises(ValueError):
        neo4j_io.read_query(Recorder(), "MATCH (n) DETACH DELETE n")
    for uri in ("bolt://example.com:7687", "http://localhost:17474", "neo4j+s://10.0.0.1:7687"):
        with pytest.raises(ValueError):
            neo4j_io.connect(uri, "neo4j", "unused")


# ---------- native tests (dedicated server only) ----------

@pytest.fixture(scope="module")
def native_db():
    uri = os.environ["COLLECTIONS_TEST_NEO4J_URI"]
    assert uri.rstrip("/").endswith(":17687"), "Native tests run only on the dedicated test server (port 17687)"
    driver = neo4j_io.connect(uri, os.getenv("COLLECTIONS_TEST_NEO4J_USER", "neo4j"),
                              os.environ["COLLECTIONS_TEST_NEO4J_PASSWORD"])
    database = os.getenv("COLLECTIONS_TEST_NEO4J_DATABASE", "neo4j")
    try:
        yield driver, database
    finally:
        with driver.session(database=database) as session:
            session.run("MATCH (n:IsolationProbe) DETACH DELETE n").consume()
            session.run("MATCH (n:ForeignTestEntity) DETACH DELETE n").consume()
            session.run("MATCH (n:CollectionsEntity) DETACH DELETE n").consume()
        driver.close()


def _count(driver, database, cypher):
    with driver.session(database=database) as session:
        return session.run(cypher).single()[0]


@native
def test_native_connection(native_db):
    driver, database = native_db
    driver.verify_connectivity()
    assert _count(driver, database, "RETURN 1") == 1


@native
def test_native_initial_and_repeated_import(native_db):
    driver, database = native_db
    g = lineage_snapshot()
    for _ in range(2):
        neo4j_io.load_graph(driver, g, database=database)
        assert neo4j_io.consistency(driver, g, database=database)["matches"]
    assert _count(driver, database, "MATCH (n:CollectionsEntity) RETURN count(n)") == g.number_of_nodes()


@native
def test_native_snapshot_replacement_removes_obsolete_relationships_and_nodes(native_db):
    driver, database = native_db
    neo4j_io.load_graph(driver, lineage_snapshot(), database=database)
    smaller = lineage_snapshot(with_payment_2=False)
    neo4j_io.load_graph(driver, smaller, database=database)
    assert neo4j_io.consistency(driver, smaller, database=database)["matches"]
    assert _count(driver, database, "MATCH (:CollectionsEntity {id:'Account:SYN-A2'})-[r:TARGETED_IN]->() RETURN count(r)") == 0
    assert _count(driver, database, "MATCH (n:CollectionsEntity {id:'Payment:SYN-P2'}) RETURN count(n)") == 0


@native
def test_native_rollback_keeps_previous_snapshot(native_db):
    driver, database = native_db
    full = lineage_snapshot()
    neo4j_io.load_graph(driver, full, database=database)
    with driver.session(database=database) as session:
        session.run("MATCH (p:CollectionsEntity {id:'Payment:SYN-P2'}) "
                    "CREATE (f:ForeignTestEntity {id:'foreign-1'})-[:REFERS_TO]->(p)").consume()
    with pytest.raises(Exception):
        neo4j_io.load_graph(driver, lineage_snapshot(with_payment_2=False), database=database)
    assert neo4j_io.consistency(driver, full, database=database)["matches"]
    with driver.session(database=database) as session:
        session.run("MATCH (n:ForeignTestEntity) DETACH DELETE n").consume()


@native
def test_native_namespace_isolation(native_db):
    driver, database = native_db
    with driver.session(database=database) as session:
        session.run("CREATE (:IsolationProbe {id:'probe-1'})").consume()
    neo4j_io.load_graph(driver, lineage_snapshot(), database=database)
    neo4j_io.load_graph(driver, lineage_snapshot(with_payment_2=False), database=database)
    assert _count(driver, database, "MATCH (n:IsolationProbe {id:'probe-1'}) RETURN count(n)") == 1


@native
def test_native_named_queries_return_expected_values(native_db):
    driver, database = native_db
    neo4j_io.load_graph(driver, lineage_snapshot(), database=database)
    lineage = neo4j_io.read_query(driver, "metric_lineage", "Metric:recovery_rate", database=database)
    assert lineage == [{"table": "payments", "source": "raw_snapshot/payments.csv"}]
    targeted = neo4j_io.read_query(driver, "campaign_accounts", "Campaign:SYN-C1", database=database)
    assert targeted == [{"targeted_accounts": 2}]
    payments = sorted(neo4j_io.read_query(driver, "account_payments", "Account:SYN-A1", database=database),
                      key=lambda r: r["status"])
    assert payments == [{"status": "FAILED", "payments": 1, "amount": 50.0},
                        {"status": "SUCCESS", "payments": 1, "amount": 100.0}]


@native
def test_native_copilot_route_reads_the_loaded_snapshot(native_db, monkeypatch):
    from collections_ai import agent
    driver, database = native_db
    g = lineage_snapshot()
    neo4j_io.load_graph(driver, g, database=database)
    uri = os.environ["COLLECTIONS_TEST_NEO4J_URI"]
    user = os.getenv("COLLECTIONS_TEST_NEO4J_USER", "neo4j")
    password = os.environ["COLLECTIONS_TEST_NEO4J_PASSWORD"]
    monkeypatch.setattr(neo4j_io, "configured_driver", lambda: neo4j_io.connect(uri, user, password))
    answer = agent.Copilot(con=object()).ask("Show Neo4j graph statistics")
    assert answer.status == "answered" and answer.route == "neo4j"
    assert f"{g.number_of_nodes():,} CollectionsEntity nodes" in answer.text
