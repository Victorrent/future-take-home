"""PoLP read-handle isolation (A2-R25).

The read handle is a CAPABILITY: it exposes no mutators AND does not leak the
live MultiDiGraph back to its holder. In-process isolation is advisory (the true
boundary is the Neo4j read-role in production); this proves the in-process leak
is closed and that every read still works.
"""

from __future__ import annotations

import networkx as nx

from kg.graph_store import InMemoryGraph
from kg.models import GraphEdge, GraphNode


def _seeded() -> InMemoryGraph:
    store = InMemoryGraph()
    w = store.write()
    w.add_node(GraphNode(id="a", graph="member_context", type="Member", props={}))
    w.add_node(GraphNode(id="b", graph="member_context", type="Member", props={}))
    w.add_edge(GraphEdge.model_validate({"from": "a", "to": "b", "type": "FOR_MEMBER"}))
    return store


def test_read_handle_exposes_no_mutator_and_no_live_graph():
    read = _seeded().read()

    # No mutators on the read surface.
    assert not hasattr(read, "add_node"), "read handle must expose no add_node"
    assert not hasattr(read, "add_edge"), "read handle must expose no add_edge"

    # The live MultiDiGraph must not be reachable under ANY attribute on the
    # handle — not the public `_g`, and not the name-mangled `_ReadHandle__g`
    # that `self.__g = g` produces (name mangling is not access control: a
    # single getattr defeats it). A holder of read() must hold a capability,
    # never the live backing graph.
    leaked = [
        name
        for name in vars(read)
        if isinstance(getattr(read, name), nx.MultiDiGraph)
    ]
    assert not leaked, f"read handle leaks the live MultiDiGraph via {leaked}"


def test_read_handle_holder_cannot_mutate_or_delete_the_store():
    store = _seeded()
    read = store.read()

    # An adversary holding only read() must NOT be able to reach a writable
    # backing graph through any attribute and forge raw networkx writes that
    # skip the Pydantic + provenance seam.
    for name, value in vars(read).items():
        if isinstance(value, nx.MultiDiGraph):
            raise AssertionError(
                f"read handle exposes mutable graph via getattr(read, {name!r})"
            )

    # Reads still observe the seeded state; no write/delete capability exists.
    assert read.has_node("a")
    assert read.has_node("b")


def test_read_handle_reads_still_work():
    read = _seeded().read()
    assert read.has_node("a")
    assert read.get_node("a") is not None
    assert read.neighbors("a", "FOR_MEMBER") == ["b"]
    assert [n.id for n in read.nodes_by_type("Member")] == ["a", "b"]
    assert [e.to for e in read.out_edges("a")] == ["b"]
    assert [e.from_ for e in read.in_edges("b")] == ["a"]
