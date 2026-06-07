"""In-memory GraphStore behind least-privilege read/write handles.

PoLP (A2-R25, per-agent boundary): the retrieval path is handed ONLY a
`ReadGraph` (read-only traversal). The write path (ingestion + provenance
persistence) is the ONLY surface that holds a `WriteGraph`. The handles are
distinct objects over a SHARED backing networkx graph, so a holder of the read
handle has no `add_node`/`add_edge`/`persist_decision_run` to call.

`InMemoryGraph` is the v1-core store (networkx, MultiDiGraph). Neo4j is a future
adapter that implements the same two protocols — no live Neo4j is required.

All writes go through the Pydantic seam models (GraphNode/GraphEdge/DecisionRun/
ProvenanceDecision), so the write path is Pydantic-validated
(gate: assert_graph_models_pydantic_validated).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

import networkx as nx

from kg.models import (
    DecisionRun,
    EdgeType,
    GraphEdge,
    GraphNode,
    NodeType,
    ProvenanceDecision,
)


# ── Protocols (the typed seam the next stages bind to) ────────────────────────
@runtime_checkable
class ReadGraph(Protocol):
    """Read-only traversal surface. Handed to the retrieval path (PoLP)."""

    def get_node(self, node_id: str) -> GraphNode | None:
        """Return the node by id, or None if absent."""
        ...

    def has_node(self, node_id: str) -> bool:
        """True iff a node with this id exists."""
        ...

    def nodes_by_type(self, node_type: NodeType) -> list[GraphNode]:
        """All nodes whose type matches `node_type`."""
        ...

    def out_edges(
        self, node_id: str, edge_type: EdgeType | None = None
    ) -> list[GraphEdge]:
        """Outgoing edges from `node_id`, optionally filtered by edge type."""
        ...

    def in_edges(
        self, node_id: str, edge_type: EdgeType | None = None
    ) -> list[GraphEdge]:
        """Incoming edges to `node_id`, optionally filtered by edge type."""
        ...

    def neighbors(
        self, node_id: str, edge_type: EdgeType | None = None
    ) -> list[str]:
        """Ids of successor nodes reachable via an outgoing edge (filtered)."""
        ...


@runtime_checkable
class GraphStore(Protocol):
    """Store-level seam: hands out the narrow read/write handles (PoLP).

    Both InMemoryGraph and the Neo4j adapter satisfy this, so the API can be
    typed against the store without knowing which backend it holds.
    """

    def read(self) -> ReadGraph: ...

    def write(self) -> WriteGraph: ...


@runtime_checkable
class WriteGraph(Protocol):
    """Mutating surface. Held ONLY by ingestion + provenance persistence (PoLP).

    Every write is a validated Pydantic seam model.
    """

    def add_node(self, node: GraphNode) -> None:
        """Upsert a validated GraphNode."""
        ...

    def add_edge(self, edge: GraphEdge) -> None:
        """Add a validated, typed, directed GraphEdge."""
        ...

    def persist_decision_run(
        self,
        run: DecisionRun,
        decisions: list[ProvenanceDecision] | None = None,
    ) -> str:
        """Persist a DecisionRun (+ optional ProvenanceDecisions) as provenance
        nodes/edges. Returns the runId."""
        ...


# ── Read handle ───────────────────────────────────────────────────────────────
class _ReadHandle:
    """Read-only view over a shared MultiDiGraph. A true capability.

    The backing graph is captured in a per-instance CLOSURE, never stored as an
    instance attribute, so a read-handle holder cannot reach the live
    MultiDiGraph through any `getattr` (name mangling is not access control — a
    single `getattr(read, '_ReadHandle__g')` defeats it). The only surface is
    the six read methods bound below; there is no path back to a mutable graph.
    """

    def __init__(self, g: nx.MultiDiGraph) -> None:
        def get_node(node_id: str) -> GraphNode | None:
            if node_id not in g:
                return None
            return g.nodes[node_id]["model"]

        def has_node(node_id: str) -> bool:
            return node_id in g

        def nodes_by_type(node_type: NodeType) -> list[GraphNode]:
            return [
                data["model"]
                for _, data in g.nodes(data=True)
                if data["model"].type == node_type
            ]

        def out_edges(
            node_id: str, edge_type: EdgeType | None = None
        ) -> list[GraphEdge]:
            if node_id not in g:
                return []
            out: list[GraphEdge] = []
            for _, _, data in g.out_edges(node_id, data=True):
                edge: GraphEdge = data["model"]
                if edge_type is None or edge.type == edge_type:
                    out.append(edge)
            return out

        def in_edges(
            node_id: str, edge_type: EdgeType | None = None
        ) -> list[GraphEdge]:
            if node_id not in g:
                return []
            out: list[GraphEdge] = []
            for _, _, data in g.in_edges(node_id, data=True):
                edge: GraphEdge = data["model"]
                if edge_type is None or edge.type == edge_type:
                    out.append(edge)
            return out

        def neighbors(
            node_id: str, edge_type: EdgeType | None = None
        ) -> list[str]:
            return [e.to for e in out_edges(node_id, edge_type)]

        self.get_node = get_node
        self.has_node = has_node
        self.nodes_by_type = nodes_by_type
        self.out_edges = out_edges
        self.in_edges = in_edges
        self.neighbors = neighbors


# ── Write handle ──────────────────────────────────────────────────────────────
class _WriteHandle:
    """Mutating view over a shared MultiDiGraph. The only surface with writers."""

    def __init__(self, g: nx.MultiDiGraph) -> None:
        self._g = g

    def add_node(self, node: GraphNode) -> None:
        # Re-validate the seam model on the write path (defensive; cheap).
        node = GraphNode.model_validate(node.model_dump(by_alias=True))
        self._g.add_node(node.id, model=node)

    def add_edge(self, edge: GraphEdge) -> None:
        edge = GraphEdge.model_validate(edge.model_dump(by_alias=True))
        # Guard against phantom nodes: networkx auto-creates a model-less node for
        # any unseen endpoint, which then breaks nodes_by_type() traversal. A
        # degraded run can legitimately carry a blank target (e.g. an empty
        # `aboutExerciseId` when nothing was selected or filtered) — skip those
        # rather than corrupt the store.
        if not edge.from_ or not edge.to:
            return
        self._g.add_edge(edge.from_, edge.to, key=edge.type, model=edge)

    def persist_decision_run(
        self,
        run: DecisionRun,
        decisions: list[ProvenanceDecision] | None = None,
    ) -> str:
        run = DecisionRun.model_validate(run.model_dump())
        run_node = GraphNode(
            id=run.runId,
            graph="member_context",
            type="DecisionRun",
            props=run.model_dump(),
        )
        self._g.add_node(run_node.id, model=run_node)

        for eid in run.selectedExerciseIds:
            self.add_edge(
                GraphEdge.model_validate({"from": run.runId, "to": eid, "type": "SELECTED"})
            )
        for eid in run.filteredOutExerciseIds:
            self.add_edge(
                GraphEdge.model_validate({"from": run.runId, "to": eid, "type": "FILTERED_OUT"})
            )
        for rid in run.usedRuleIds:
            self.add_edge(
                GraphEdge.model_validate({"from": run.runId, "to": rid, "type": "USED_RULE"})
            )

        for d in decisions or []:
            d = ProvenanceDecision.model_validate(d.model_dump())
            d_node = GraphNode(
                id=d.decisionId,
                graph="member_context",
                type="ProvenanceDecision",
                props=d.model_dump(),
            )
            self._g.add_node(d_node.id, model=d_node)
            self.add_edge(
                GraphEdge.model_validate({"from": d.decisionId, "to": run.runId, "type": "IN_RUN"})
            )
            self.add_edge(
                GraphEdge.model_validate(
                    {"from": d.decisionId, "to": d.aboutExerciseId, "type": "ABOUT_EXERCISE"}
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
class InMemoryGraph:
    """networkx-backed GraphStore exposing distinct read()/write() handles.

    Both handles share ONE MultiDiGraph; PoLP is enforced by handing callers
    the narrow handle for their role. Neo4j is a future adapter with the same
    read()/write() contract — not required for v1-core.
    """

    def __init__(self) -> None:
        self._g: nx.MultiDiGraph = nx.MultiDiGraph()
        self._read = _ReadHandle(self._g)
        self._write = _WriteHandle(self._g)

    def read(self) -> ReadGraph:
        """Return the read-only handle (hand THIS to the retrieval path)."""
        return self._read

    def write(self) -> WriteGraph:
        """Return the mutating handle (ingestion + provenance only)."""
        return self._write
