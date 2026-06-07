"""End-to-end pipeline test — runs the LangGraph runtime with the STUB generator.

Hermetic: no network, no LLM, no API key (the stub generator builds the workout
straight from the slice). Exercises the full graph for the seed member + a
knee-safe ask, then a thin-context member to fire the degrade edge.

Asserts (from the task spec):
  1. NO contraindicated exercise id appears anywhere in the output.
  2. Provenance is present (filteredOut paths / slice provenance).
  3. A DecisionRun was persisted to the graph (one run + one ProvenanceDecision).
  4. The degrade edge fires for a thin-context member (no conditions / no
     candidates -> "synthesis unavailable — manual review", nothing fabricated).
"""

from __future__ import annotations

from kg.generate import DeterministicStubGenerator
from kg.graph_store import InMemoryGraph
from kg.ingest import load_graph
from kg.models import GraphNode, RecommendationRequest
from kg.retrieve import global_contraindicated
from kg.runtime import RecommendationPipeline

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera (seed), left-knee injury
PRACTITIONER = "prac_coach_sam"
ROLE = "role_coach"


def _seed_pipeline() -> tuple[RecommendationPipeline, InMemoryGraph]:
    store = load_graph()
    pipeline = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    return pipeline, store


# ── Test 1 — full happy path: knee-safe ask, no contraindicated id leaks ──────
def test_pipeline_excludes_contraindicated_and_persists_run():
    pipeline, store = _seed_pipeline()
    read = store.read()

    # The deterministic closure over Jordan's conditions must be non-empty (the
    # seed has a left-knee injury contraindicating squats/plyo). This anchors the
    # "no contraindicated id leaks" assertion to a real exclusion set.
    contraindicated = global_contraindicated(read, SEED_MEMBER)
    assert contraindicated, "seed member must have a non-empty contraindication closure"

    # A GRAPH-GROUNDED ask (upper-body patterns survive Jordan's knee closure) so
    # the happy path synthesizes a real plan; her knee closure is non-empty
    # regardless of the ask, so the "no contraindicated id leaks" assertions still
    # bite. A knee-SAFE lower-body ask is, for Jordan, entirely vector-only and
    # correctly degrades (see test_degrade_paths) — not the happy path under test.
    request = RecommendationRequest(
        memberId=SEED_MEMBER,
        ask="upper body push and pull session",
        timeWindowMin=50,
    )
    response = pipeline.run(request, practitioner_id=PRACTITIONER, role_id=ROLE)

    # 1 · NO contraindicated id anywhere in the synthesized output.
    workout_ids = {
        ex.exerciseId for block in response.workout for ex in block.exercises
    }
    selected_ids = {e.exerciseId for e in response.exercises}
    assert workout_ids.isdisjoint(contraindicated), (
        "a contraindicated exercise leaked into the workout — safety closure bypassed"
    )
    assert selected_ids.isdisjoint(contraindicated), (
        "a contraindicated exercise leaked into the selected set"
    )
    # The slice-level removed set must equal the closure (retrieval reused it).
    assert set(response.safety.removedExerciseIds) == contraindicated
    assert response.safety.passed is True

    # Both retrieval modes contributed is implied by a non-empty plan; assert the
    # plan is real (not degraded) for the happy path.
    assert response.workout, "happy path must synthesize a workout"
    assert response.recommendation != "synthesis unavailable — manual review"
    assert any(b.phase == "main" for b in response.workout)

    # 2 · Provenance present: every contraindicated id has a filteredOut entry
    # carrying a GraphPath (auditable exclusion).
    assert response.filteredOut, "filteredOut provenance must be present"
    filtered_ids = {f.exerciseId for f in response.filteredOut}
    assert filtered_ids == contraindicated
    assert all(f.path is not None for f in response.filteredOut)

    # 3 · A DecisionRun was persisted to the graph (runId set + node exists +
    # one ProvenanceDecision linked via IN_RUN).
    assert response.runId, "response must carry the persisted runId"
    run_node = read.get_node(response.runId)
    assert run_node is not None and run_node.type == "DecisionRun"
    assert run_node.props["memberId"] == SEED_MEMBER
    # The run records the contraindicated set as filteredOutExerciseIds.
    assert set(run_node.props["filteredOutExerciseIds"]) == contraindicated

    decision_nodes = read.nodes_by_type("ProvenanceDecision")
    assert len(decision_nodes) == 1, "exactly ONE ProvenanceDecision per run"
    dec = decision_nodes[0]
    # IN_RUN edge ties the decision to the run; ABOUT_EXERCISE ties it to a node.
    in_run_targets = read.neighbors(dec.id, "IN_RUN")
    assert response.runId in in_run_targets


# ── Test 2 — degrade edge fires on a thin-context member ──────────────────────
def test_degrade_edge_fires_on_thin_context_member():
    """A member with NO conditions and NO candidate-relevant context degrades
    deterministically ('synthesis unavailable — manual review') and fabricates
    nothing. Still persists a DecisionRun for auditability."""
    pipeline, store = _seed_pipeline()
    writer = store.write()

    # Add a brand-new member with no conditions, no goals, no relevant terms.
    thin_member_id = "mbr_THIN_EMPTY"
    writer.add_node(
        GraphNode(
            id=thin_member_id,
            graph="member_context",
            type="Member",
            props={"name": "Thin Context"},
        )
    )

    # An ask whose terms resolve to nothing actionable -> no graph candidates;
    # combined with the thin floor this routes through the degrade edge.
    request = RecommendationRequest(
        memberId=thin_member_id,
        ask="zzzqxw nonsense token unmatched gibberish",
    )
    response = pipeline.run(request, practitioner_id=PRACTITIONER, role_id=ROLE)

    # Degrade signature: thinContext + the honest manual-review message + NO
    # synthesized workout (nothing fabricated).
    assert response.safety.thinContext is True, "thin-context member must degrade"
    assert response.recommendation == "synthesis unavailable — manual review"
    assert response.workout == [], "degrade must NOT fabricate a workout"
    assert response.exercises == []

    # A DecisionRun is still persisted (auditability of the degrade).
    assert response.runId
    run_node = store.read().get_node(response.runId)
    assert run_node is not None and run_node.type == "DecisionRun"
    assert run_node.props["memberId"] == thin_member_id
