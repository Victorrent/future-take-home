"""A2-R5 — GraphPath-backed explanation trace.

Every recommendation must be explainable by tracing to GRAPH RELATIONSHIPS, not
prose. The contract: `RecommendationResponse.explanation` is an `ExplanationTrace`
carrying >=1 `ExplanationClaim`, and EACH claim is `supportedBy` a NON-EMPTY
`GraphPath` (it has at least one node AND at least one edge) — so no claim can be
made without a graph path backing it.

Hermetic: no network, no LLM, no Neo4j — runs the LangGraph runtime with the
deterministic stub generator over the seeded in-memory graph.
"""

from __future__ import annotations

from kg.generate import DeterministicStubGenerator
from kg.graph_store import InMemoryGraph
from kg.ingest import load_graph
from kg.models import (
    ExplanationClaim,
    ExplanationTrace,
    GraphPath,
    RecommendationRequest,
)
from kg.retrieve import global_contraindicated
from kg.runtime import RecommendationPipeline

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera (seed), left-knee injury
PRACTITIONER = "prac_coach_sam"
ROLE = "role_coach"


def _seed_pipeline() -> tuple[RecommendationPipeline, InMemoryGraph]:
    store = load_graph()
    pipeline = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    return pipeline, store


def _assert_nonempty_path(path: GraphPath) -> None:
    """A GraphPath that traces to graph relationships has nodes AND edges."""
    assert isinstance(path, GraphPath)
    assert path.nodes, "claim's supportedBy GraphPath must have >=1 node"
    assert path.edges, (
        "claim's supportedBy GraphPath must have >=1 edge — a claim must trace "
        "to a graph RELATIONSHIP, not just a bare node or prose"
    )


# ── Test 1 — happy path: explanation is a GraphPath-backed trace ──────────────
def test_explanation_is_graphpath_backed_trace():
    pipeline, store = _seed_pipeline()
    read = store.read()

    contraindicated = global_contraindicated(read, SEED_MEMBER)
    assert contraindicated, "seed member must have a non-empty contraindication closure"

    request = RecommendationRequest(
        memberId=SEED_MEMBER,
        # Graph-grounded ask so the happy path selects exercises (a knee-SAFE
        # lower-body ask is vector-only for Jordan and correctly degrades).
        ask="upper body push and pull session",
        timeWindowMin=50,
    )
    response = pipeline.run(request, practitioner_id=PRACTITIONER, role_id=ROLE)

    # explanation is an ExplanationTrace, NOT a plain str.
    assert isinstance(response.explanation, ExplanationTrace), (
        "explanation must be an ExplanationTrace (structured, graph-backed), not str"
    )
    assert not isinstance(response.explanation, str)

    # >=1 claim, each an ExplanationClaim with text + a NON-EMPTY GraphPath.
    claims = response.explanation.claims
    assert len(claims) >= 1, "explanation must carry at least one claim"
    for claim in claims:
        assert isinstance(claim, ExplanationClaim)
        assert claim.text, "every claim must have prose text"
        _assert_nonempty_path(claim.supportedBy)


def test_explanation_has_claim_for_selected_and_excluded():
    """The trace explains BOTH why exercises were selected and why others were
    excluded — each backed by its own graph path."""
    pipeline, store = _seed_pipeline()

    request = RecommendationRequest(
        memberId=SEED_MEMBER,
        # Graph-grounded ask so the happy path selects exercises AND Jordan's knee
        # closure still supplies excluded claims.
        ask="upper body push and pull session",
        timeWindowMin=50,
    )
    response = pipeline.run(request, practitioner_id=PRACTITIONER, role_id=ROLE)

    selected_ids = {e.exerciseId for e in response.exercises}
    excluded_ids = set(response.safety.removedExerciseIds)
    assert selected_ids, "happy path must select at least one exercise"
    assert excluded_ids, "seed member has contraindications to explain"

    claims = response.explanation.claims
    # Each claim's supporting path references at least one exercise we can tie
    # back to either the selected set or the excluded set.
    path_exercise_ids: set[str] = set()
    for claim in claims:
        _assert_nonempty_path(claim.supportedBy)
        for node in claim.supportedBy.nodes:
            if node.type == "Exercise":
                path_exercise_ids.add(node.id)

    assert path_exercise_ids & selected_ids, (
        "at least one claim must trace a SELECTED exercise to the graph"
    )
    assert path_exercise_ids & excluded_ids, (
        "at least one claim must trace an EXCLUDED (contraindicated) exercise"
    )


def test_excluded_claim_path_traces_a_contraindication_edge():
    """An exclusion claim's GraphPath must carry a real contraindication-closure
    relationship (USES_PATTERN / STRESSES / AFFECTS_REGION / CONTRAINDICATES /
    SENSITIZES / BILATERAL_PAIR / PART_OF) — not an edgeless node list."""
    pipeline, store = _seed_pipeline()

    request = RecommendationRequest(
        memberId=SEED_MEMBER,
        ask="Build me a lower-body session that's safe for my knee",
        timeWindowMin=50,
    )
    response = pipeline.run(request, practitioner_id=PRACTITIONER, role_id=ROLE)
    excluded_ids = set(response.safety.removedExerciseIds)

    closure_edge_types = {
        "USES_PATTERN",
        "STRESSES",
        "AFFECTS_REGION",
        "CONTRAINDICATES",
        "SENSITIZES",
        "BILATERAL_PAIR",
        "PART_OF",
    }

    exclusion_claims = [
        c
        for c in response.explanation.claims
        if any(n.type == "Exercise" and n.id in excluded_ids for n in c.supportedBy.nodes)
    ]
    assert exclusion_claims, "must have at least one exclusion claim"
    for claim in exclusion_claims:
        edge_types = {e.type for e in claim.supportedBy.edges}
        assert edge_types & closure_edge_types, (
            "an exclusion claim must trace a contraindication relationship edge"
        )
