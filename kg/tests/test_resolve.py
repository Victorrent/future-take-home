"""3-pass resolver — exact / fuzzy / embedding, and ABSTAIN.

The resolver must (a) resolve a clean term via the cheapest pass that clears its
threshold, and (b) ABSTAIN — never silently guess — on a term nothing matches.
A wrong guess is more dangerous than an honest abstain, because downstream
safety depends on traversal from the resolved node.
"""

from __future__ import annotations

from kg.graph_store import InMemoryGraph
from kg.models import GraphNode
from kg.resolve import ConceptResolver


def _graph() -> InMemoryGraph:
    store = InMemoryGraph()
    w = store.write()
    for nid, ntype, label in [
        ("joint_knee", "Joint", "knee"),
        ("joint_shoulder", "Joint", "shoulder"),
        ("mp_lower_push_squat", "MovementPattern", "lower push - squat"),
        ("eq_kettlebell", "Equipment", "Kettlebell"),
    ]:
        w.add_node(
            GraphNode(id=nid, graph="movement_clinical", type=ntype, props={"label": label})
        )
    return store


def test_exact_pass_resolves_clean_term():
    resolver = ConceptResolver(_graph().read())
    res = resolver.resolve("knee")
    assert res.status == "resolved"
    assert res.resolvedVia == "exact"
    assert res.resolvedNodeId == "joint_knee"
    assert res.confidence == 1.0


def test_fuzzy_pass_resolves_near_miss():
    resolver = ConceptResolver(_graph().read())
    # "kettlebel" (typo) should NOT match exactly but should clear fuzzy.
    res = resolver.resolve("kettlebel")
    assert res.status == "resolved"
    assert res.resolvedVia in ("fuzzy", "embedding")
    assert res.resolvedNodeId == "eq_kettlebell"


def test_abstain_on_unmatched_term_never_guesses():
    resolver = ConceptResolver(_graph().read())
    res = resolver.resolve("xyzzy quux nonsense")
    # ABSTAIN: no node assigned, status is unresolved (or ambiguous), via is null.
    assert res.resolvedNodeId is None, "must NOT guess a node for an unmatched term"
    assert res.status in ("unresolved", "ambiguous")
    assert res.resolvedVia is None
    assert res.confidence < res.threshold or res.status == "ambiguous"
