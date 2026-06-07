"""Hybrid threshold grounding policy (A2-R3 hardening).

`graphHops` counts traversal hops ATTEMPTED before the safety filter, so a high
count can co-exist with ZERO surviving graph candidates (every graph-reachable
exercise was contraindicated). The pipeline must therefore ground on the
POST-filter signals — `graphCandidateCount` and `topVectorScore` — not graphHops:

  * >=1 surviving graph/both candidate -> graph_grounded (generate, full plan).
  * else vector-only top score >= floor -> strong_vector (generate, but LIMITED
    relevance — labelled, not graph-selected).
  * else -> thin (degrade to manual review; never ship a weak guess as grounded).

The verified gap this closes: for Jordan (recovering knee) a knee-SAFE lower-body
ask is entirely vector-only (every knee-loading exercise is contraindicated), top
score ~0.18 < floor, yet it shipped as thinContext=False because graphHops>0.
"""

from __future__ import annotations

from kg.ingest import load_graph
from kg.models import RecommendationRequest
from kg.resolve import ConceptResolver
from kg.retrieve import GraphRagRetriever
from kg.runtime import VECTOR_ONLY_STRONG_FLOOR, _extract_terms, _relevance_mode, recommend

JORDAN = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # recovering left knee
COACH = "prac_coach_01j8f3kh2np8r0vwxy3z4q"
ROLE = "role_coach"

# Asks verified against the seed graph for Jordan:
GROUNDED_ASK = "upper body push and pull session"  # surviving graph candidates
STRONG_VECTOR_ASK = "plank side plank"              # vector-only, top score >= floor
WEAK_VECTOR_ASK = "lower body safe for my knee"     # vector-only, top score < floor


def _slice(ask: str):
    g = load_graph().read()
    r = GraphRagRetriever(g)
    resolver = ConceptResolver(g, embedder=r._embedder)
    resolved = resolver.resolve_terms(_extract_terms(ask))
    return r.retrieve(JORDAN, ask, resolved, "p", ROLE)


def test_graph_grounded_slice_has_surviving_graph_candidate():
    sl = _slice(GROUNDED_ASK)
    assert sl.retrieval.graphCandidateCount >= 1
    assert _relevance_mode(sl) == "graph_grounded"


def test_strong_vector_only_slice_is_admitted_as_limited_relevance():
    sl = _slice(STRONG_VECTOR_ASK)
    assert sl.retrieval.graphCandidateCount == 0, "fixture must be vector-only"
    assert sl.retrieval.topVectorScore >= VECTOR_ONLY_STRONG_FLOOR
    assert _relevance_mode(sl) == "strong_vector"


def test_weak_vector_only_slice_is_thin_despite_attempted_graph_hops():
    sl = _slice(WEAK_VECTOR_ASK)
    # The bug signature: many ATTEMPTED hops but ZERO surviving graph candidates.
    assert sl.retrieval.graphHops > 0, "graph traversal was attempted"
    assert sl.retrieval.graphCandidateCount == 0, "but nothing survived the closure"
    assert sl.retrieval.topVectorScore < VECTOR_ONLY_STRONG_FLOOR
    assert _relevance_mode(sl) == "thin"


def test_pipeline_degrades_the_verified_weak_vector_seed_ask():
    """REGRESSION: the exact verified probe must now DEGRADE, not ship vector-only
    exercises as a non-thin graph-grounded plan."""
    g = load_graph()
    resp = recommend(
        g,
        RecommendationRequest(memberId=JORDAN, ask=WEAK_VECTOR_ASK),
        practitioner_id=COACH,
        role_id=ROLE,
    )
    assert resp.safety.thinContext is True, "weak vector-only ask must degrade"
    assert resp.safety.relevanceMode == "thin"
    assert resp.recommendation == "synthesis unavailable — manual review"
    assert resp.workout == [], "degrade must NOT ship a fabricated plan"


def test_pipeline_surfaces_strong_vector_for_review_not_as_graph_grounded():
    """Graph-only auto-prescription + human-in-the-loop: a strong vector-only ask
    still SURFACES the safe candidates (so the coach can review + finalize), but is
    flagged thinContext=True / limited-relevance — never presented as a graph-grounded
    auto-plan. Only graph_grounded ships as thinContext=False."""
    g = load_graph()
    resp = recommend(
        g,
        RecommendationRequest(memberId=JORDAN, ask=STRONG_VECTOR_ASK),
        practitioner_id=COACH,
        role_id=ROLE,
    )
    assert resp.workout, "strong vector-only must still surface candidates for coach review"
    assert resp.safety.relevanceMode == "strong_vector"
    assert resp.safety.thinContext is True, "vector-only is not graph-grounded → flagged thin"
    assert "limited-relevance" in resp.recommendation.lower()
    assert "review" in resp.recommendation.lower()


def test_pipeline_graph_grounded_is_labelled_graph_selected():
    g = load_graph()
    resp = recommend(
        g,
        RecommendationRequest(memberId=JORDAN, ask=GROUNDED_ASK),
        practitioner_id=COACH,
        role_id=ROLE,
    )
    assert resp.workout
    assert resp.safety.relevanceMode == "graph_grounded"
    assert "graph-filtered" in resp.recommendation.lower()
