"""Neo4j adapter — the SAME ReadGraph/WriteGraph protocols as kg.graph_store.

This is the production store for the `docker compose up` run. It implements the
identical least-privilege seam: `Neo4jReadGraph` exposes ONLY traversal,
`Neo4jWriteGraph` exposes ONLY the validated-write surface (PoLP, A2-R25). Both
operate over the same bolt driver/database; the read handle simply has no
mutators to call.

EVERY write goes through the Pydantic seam models (GraphNode / GraphEdge /
DecisionRun / ProvenanceDecision) — same invariant as the in-memory store, so a
swap of stores cannot bypass validation.

Hermetic note: tests use the in-memory store; nothing here is imported on the
test path and the `neo4j` driver is imported lazily inside the constructor, so
importing this module never requires a live Neo4j. Storage model:

  * Every node is a `:KGNode` with `id`, `graph`, `type`, and flattened `props`
    (stored under a `props_json` string so arbitrary prop shapes round-trip).
  * Every edge is a relationship whose `type` is the seam EdgeType, carrying an
    optional `props_json`. `from`/`to` map to the KGNode `id`s.

The Cypher mirrors the networkx semantics 1:1 (out_edges / in_edges / neighbors /
nodes_by_type), so the retrieval + safety closure traverse identically.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

from kg.models import (
    DecisionRun,
    EdgeType,
    GraphEdge,
    GraphNode,
    NodeType,
    ProvenanceDecision,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from neo4j import Driver


def _props_to_storage(props: dict[str, Any] | None) -> str:
    """Serialize an arbitrary props dict to a JSON string for Neo4j storage."""
    return json.dumps(props or {}, default=str)


def _props_from_storage(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def _node_from_record(record: dict[str, Any]) -> GraphNode:
    return GraphNode(
        id=record["id"],
        graph=record["graph"],
        type=record["type"],
        props=_props_from_storage(record.get("props_json")),
    )


def _edge_from_record(record: dict[str, Any]) -> GraphEdge:
    return GraphEdge.model_validate(
        {
            "from": record["from"],
            "to": record["to"],
            "type": record["type"],
            "props": _props_from_storage(record.get("props_json")) or None,
        }
    )


# ── Read handle (traversal only — PoLP) ───────────────────────────────────────
class Neo4jReadGraph:
    """Read-only Neo4j traversal surface. Satisfies kg.graph_store.ReadGraph."""

    def __init__(self, driver: Driver, database: str | None = None) -> None:
        self._driver = driver
        self._database = database

    def _run(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        with self._driver.session(database=self._database) as session:
            return [dict(r) for r in session.run(cypher, **params)]

    def get_node(self, node_id: str) -> GraphNode | None:
        rows = self._run(
            "MATCH (n:KGNode {id: $id}) "
            "RETURN n.id AS id, n.graph AS graph, n.type AS type, "
            "n.props_json AS props_json",
            id=node_id,
        )
        return _node_from_record(rows[0]) if rows else None

    def has_node(self, node_id: str) -> bool:
        rows = self._run(
            "MATCH (n:KGNode {id: $id}) RETURN count(n) AS c", id=node_id
        )
        return bool(rows and rows[0]["c"] > 0)

    def nodes_by_type(self, node_type: NodeType) -> list[GraphNode]:
        rows = self._run(
            "MATCH (n:KGNode {type: $type}) "
            "RETURN n.id AS id, n.graph AS graph, n.type AS type, "
            "n.props_json AS props_json",
            type=node_type,
        )
        return [_node_from_record(r) for r in rows]

    def out_edges(
        self, node_id: str, edge_type: EdgeType | None = None
    ) -> list[GraphEdge]:
        cypher = (
            "MATCH (n:KGNode {id: $id})-[r:EDGE]->(m:KGNode) "
            + ("WHERE r.type = $etype " if edge_type else "")
            + "RETURN n.id AS `from`, m.id AS `to`, r.type AS type, "
            "r.props_json AS props_json"
        )
        rows = self._run(cypher, id=node_id, etype=edge_type)
        return [_edge_from_record(r) for r in rows]

    def in_edges(
        self, node_id: str, edge_type: EdgeType | None = None
    ) -> list[GraphEdge]:
        cypher = (
            "MATCH (n:KGNode)-[r:EDGE]->(m:KGNode {id: $id}) "
            + ("WHERE r.type = $etype " if edge_type else "")
            + "RETURN n.id AS `from`, m.id AS `to`, r.type AS type, "
            "r.props_json AS props_json"
        )
        rows = self._run(cypher, id=node_id, etype=edge_type)
        return [_edge_from_record(r) for r in rows]

    def neighbors(
        self, node_id: str, edge_type: EdgeType | None = None
    ) -> list[str]:
        return [e.to for e in self.out_edges(node_id, edge_type)]

    def node_count(self) -> int:
        """Total KGNode count — coarse boot-time signal."""
        rows = self._run("MATCH (n:KGNode) RETURN count(n) AS c")
        return int(rows[0]["c"]) if rows else 0

    def type_count(self, node_type: NodeType) -> int:
        """Count of KGNodes of one type — the per-family seed-completeness signal."""
        rows = self._run(
            "MATCH (n:KGNode {type: $type}) RETURN count(n) AS c", type=node_type
        )
        return int(rows[0]["c"]) if rows else 0


# ── Write handle (validated mutation only — PoLP) ─────────────────────────────
class Neo4jWriteGraph:
    """Mutating Neo4j surface. Satisfies kg.graph_store.WriteGraph.

    Every write is a re-validated Pydantic seam model (same defensive validation
    as the in-memory store), so the write path stays Pydantic-validated
    regardless of which store backs it.
    """

    def __init__(self, driver: Driver, database: str | None = None) -> None:
        self._driver = driver
        self._database = database

    def _run(self, cypher: str, **params: Any) -> None:
        with self._driver.session(database=self._database) as session:
            session.run(cypher, **params)

    def ensure_constraints(self) -> None:
        """Idempotent uniqueness constraint on KGNode.id (call once at boot)."""
        self._run(
            "CREATE CONSTRAINT kgnode_id IF NOT EXISTS "
            "FOR (n:KGNode) REQUIRE n.id IS UNIQUE"
        )

    def add_node(self, node: GraphNode) -> None:
        node = GraphNode.model_validate(node.model_dump(by_alias=True))
        self._run(
            "MERGE (n:KGNode {id: $id}) "
            "SET n.graph = $graph, n.type = $type, n.props_json = $props_json",
            id=node.id,
            graph=node.graph,
            type=node.type,
            props_json=_props_to_storage(node.props),
        )

    def add_edge(self, edge: GraphEdge) -> None:
        edge = GraphEdge.model_validate(edge.model_dump(by_alias=True))
        # Same phantom-node guard as the in-memory store: a degraded run can carry
        # a blank endpoint; skip rather than MERGE a model-less node.
        if not edge.from_ or not edge.to:
            return
        self._run(
            "MATCH (a:KGNode {id: $from}) "
            "MATCH (b:KGNode {id: $to}) "
            "MERGE (a)-[r:EDGE {type: $type}]->(b) "
            "SET r.props_json = $props_json",
            **{"from": edge.from_},
            to=edge.to,
            type=edge.type,
            props_json=_props_to_storage(edge.props),
        )

    def persist_decision_run(
        self,
        run: DecisionRun,
        decisions: list[ProvenanceDecision] | None = None,
    ) -> str:
        run = DecisionRun.model_validate(run.model_dump())
        self.add_node(
            GraphNode(
                id=run.runId,
                graph="member_context",
                type="DecisionRun",
                props=run.model_dump(),
            )
        )
        for eid in run.selectedExerciseIds:
            self.add_edge(
                GraphEdge.model_validate(
                    {"from": run.runId, "to": eid, "type": "SELECTED"}
                )
            )
        for eid in run.filteredOutExerciseIds:
            self.add_edge(
                GraphEdge.model_validate(
                    {"from": run.runId, "to": eid, "type": "FILTERED_OUT"}
                )
            )
        for rid in run.usedRuleIds:
            self.add_edge(
                GraphEdge.model_validate(
                    {"from": run.runId, "to": rid, "type": "USED_RULE"}
                )
            )

        for d in decisions or []:
            d = ProvenanceDecision.model_validate(d.model_dump())
            self.add_node(
                GraphNode(
                    id=d.decisionId,
                    graph="member_context",
                    type="ProvenanceDecision",
                    props=d.model_dump(),
                )
            )
            self.add_edge(
                GraphEdge.model_validate(
                    {"from": d.decisionId, "to": run.runId, "type": "IN_RUN"}
                )
            )
            self.add_edge(
                GraphEdge.model_validate(
                    {
                        "from": d.decisionId,
                        "to": d.aboutExerciseId,
                        "type": "ABOUT_EXERCISE",
                    }
                )
            )
            for nid in d.supportedByNodeIds:
                self.add_edge(
                    GraphEdge.model_validate(
                        {"from": d.decisionId, "to": nid, "type": "SUPPORTED_BY"}
                    )
                )
        return run.runId


# ── Store ─────────────────────────────────────────────────────────────────────
class Neo4jGraph:
    """Neo4j-backed store exposing distinct read()/write() handles.

    Same contract as kg.graph_store.InMemoryGraph: hand the read handle to the
    retrieval/safety path and the write handle to ingestion/persistence only.
    The `neo4j` driver is imported lazily so importing this module never needs a
    live database (keeps the import graph hermetic for tests).
    """

    def __init__(
        self,
        uri: str,
        user: str,
        password: str,
        database: str | None = None,
    ) -> None:
        from neo4j import GraphDatabase  # lazy import — no driver needed to import

        self._driver = GraphDatabase.driver(uri, auth=(user, password))
        self._database = database
        self._read = Neo4jReadGraph(self._driver, database)
        self._write = Neo4jWriteGraph(self._driver, database)

    @classmethod
    def from_env(cls) -> Neo4jGraph:
        """Construct from env, fail-closed (ADR #6/#7).

        Secrets (`NEO4J_URI`/`NEO4J_USER`/`NEO4J_PASSWORD`, optional
        `NEO4J_DATABASE`) are injected from AWS Secrets Manager into the
        environment — there is NO insecure default. In production the URI MUST use
        a TLS scheme (`neo4j+s://` or `bolt+s://`) for encryption-in-transit; set
        `KG_REQUIRE_TLS=0` only to allow plaintext bolt in local dev.
        """
        uri = os.getenv("NEO4J_URI")
        user = os.getenv("NEO4J_USER")
        password = os.getenv("NEO4J_PASSWORD")
        missing = [
            name
            for name, value in (
                ("NEO4J_URI", uri),
                ("NEO4J_USER", user),
                ("NEO4J_PASSWORD", password),
            )
            if not value
        ]
        if missing:
            raise RuntimeError(f"missing Neo4j secrets: {', '.join(missing)}")
        if os.getenv("KG_REQUIRE_TLS", "1") == "1" and not uri.startswith(
            ("neo4j+s://", "bolt+s://")
        ):
            raise RuntimeError(
                "NEO4J_URI must use TLS (neo4j+s:// or bolt+s://); "
                "set KG_REQUIRE_TLS=0 to allow plaintext bolt in local dev"
            )
        return cls(
            uri=uri,
            user=user,
            password=password,
            database=os.getenv("NEO4J_DATABASE"),
        )

    def read(self) -> Neo4jReadGraph:
        return self._read

    def write(self) -> Neo4jWriteGraph:
        return self._write

    def seed_if_incomplete(self) -> Neo4jGraph:
        """Idempotently materialise the seed graph, CONVERGING a partial seed.

        A `node_count() == 0` guard is WRONG: a crash mid-seed (or a schema bump
        that adds nodes) leaves a NON-empty but INCOMPLETE volume that the
        empty-check skips forever. Instead we compare the persisted Exercise count
        to the catalog's expected count (the seed manifest's most stable family,
        the oracle's 50-exercise invariant): any shortfall re-runs `populate_graph`,
        which MERGEs by id and converges idempotently. Returns self for fluent boot.
        """
        from kg.ingest import EXERCISES_PATH, populate_graph  # lazy — clean import graph

        self._write.ensure_constraints()
        expected_exercises = len(json.loads(EXERCISES_PATH.read_text()))
        if self._read.type_count("Exercise") < expected_exercises:
            populate_graph(self._write)
        return self

    def close(self) -> None:
        self._driver.close()
