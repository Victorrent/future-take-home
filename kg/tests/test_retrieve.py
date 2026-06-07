"""Retrieval — both modes contribute, and candidates are POST-safety-filter.

A2-R3: graph traversal AND vector rank must both contribute (graphHops > 0 AND
vectorMatches > 0). The crown-jewel reuse: every contraindicated exercise (the
global closure) is removed from candidateExercises before the slice is returned.
"""

from __future__ import annotations

from kg.graph_store import InMemoryGraph
from kg.ingest import load_graph
from kg.resolve import ConceptResolver
from kg.retrieve import GraphRagRetriever, global_contraindicated

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"


def _retriever_and_resolver(store: InMemoryGraph):
    retriever = GraphRagRetriever(store.read())
    resolver = ConceptResolver(store.read(), embedder=retriever._embedder)
    return retriever, resolver


def test_both_modes_contribute_and_candidates_are_post_safety_filter():
    store = load_graph()
    read = store.read()
    retriever, resolver = _retriever_and_resolver(store)

    resolved = resolver.resolve_terms(["knee", "lower body", "squat"])
    slice_ = retriever.retrieve(
        member_id=SEED_MEMBER,
        ask="lower-body strength session safe for my knee",
        resolved=resolved,
        practitioner_id="prac_coach_sam",
        role_id="role_coach",
    )

    # Both retrieval modes contributed (the A2-R3 gate).
    assert slice_.retrieval.graphHops > 0, "graph traversal must contribute"
    assert slice_.retrieval.vectorMatches > 0, "vector rank must contribute"

    # The slice's contraindicated set equals the global closure...
    closure = global_contraindicated(read, SEED_MEMBER)
    assert closure, "seed member must have a non-empty closure"
    assert set(slice_.contraindicatedExerciseIds) == closure

    # ...and NONE of those ids appear in candidateExercises (post-filter).
    candidate_ids = {c.exerciseId for c in slice_.candidateExercises}
    assert candidate_ids.isdisjoint(closure), (
        "a contraindicated exercise leaked into the candidate set"
    )
    assert slice_.candidateExercises, "expected at least one safe candidate"

    # At least one vector-sourced candidate survives the safety filter (the
    # vector mode feeds the merged set). Graph traversal's contribution is the
    # graphHops count above: near a knee injury, the knee-engaging exercises it
    # surfaces are exactly the ones the closure removes, so they don't survive
    # as candidates — but the traversal still ran (graphHops > 0).
    vias = {c.via for c in slice_.candidateExercises}
    assert vias & {"vector", "both"}, "expected a vector-sourced candidate"
