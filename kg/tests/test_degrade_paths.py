"""Degrade-path robustness — LLM-down and store-poisoning regressions.

Two non-happy paths the joint oracle surfaced:

  1. LLM-DOWN: when the Generator raises (SDK timeout / 503), the LangGraph
     pipeline must DEGRADE deterministically — never crash out of the DAG, never
     fabricate a plan. (BUILD_PLAN: "mock LLM-down -> deterministic partial".)

  2. STORE INTEGRITY: a fully-degraded run carries a blank `aboutExerciseId`;
     persisting it must NOT auto-create a phantom model-less node (id "") that
     poisons every later nodes_by_type() traversal on the shared store.
"""

from __future__ import annotations

from kg.generate import DeterministicStubGenerator
from kg.ingest import load_graph
from kg.models import GraphNode, RecommendationRequest, RetrievedContextSlice, WorkoutBlock
from kg.retrieve import global_contraindicated
from kg.runtime import RecommendationPipeline

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"
PRACTITIONER = "prac_coach_sam"
ROLE = "role_coach"
DEGRADE_MSG = "synthesis unavailable — manual review"


class _ExplodingGenerator:
    """A Generator that always raises — simulates LLM-down / SDK timeout."""

    def generate_workout(self, slice_: RetrievedContextSlice) -> list[WorkoutBlock]:
        raise RuntimeError("LLM backend unavailable (simulated 503 / timeout)")


def test_llm_down_degrades_never_crashes_never_fabricates():
    store = load_graph()
    closure = global_contraindicated(store.read(), SEED_MEMBER)
    assert closure, "seed member must have a non-empty closure"

    pipeline = RecommendationPipeline(store, generator=_ExplodingGenerator())  # type: ignore[arg-type]
    # MUST NOT raise — a crash here is the bug.
    resp = pipeline.run(
        RecommendationRequest(memberId=SEED_MEMBER, ask="lower-body session safe for my knee"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )

    assert resp.recommendation == DEGRADE_MSG, "LLM-down must degrade to manual review"
    assert resp.workout == [], "LLM-down must NOT fabricate a workout"
    assert resp.exercises == []
    assert resp.safety.thinContext is True
    # No contraindicated id leaks on the failure path.
    refd = {ex.exerciseId for b in resp.workout for ex in b.exercises}
    assert refd.isdisjoint(closure)
    # Still auditable.
    assert resp.runId
    run = store.read().get_node(resp.runId)
    assert run is not None and run.type == "DecisionRun"


def test_degrade_run_does_not_poison_store_with_phantom_node():
    """A fully-degraded run (no selected/filtered ids -> blank aboutExerciseId)
    must not create a model-less node that breaks subsequent traversal."""
    store = load_graph()
    writer = store.write()
    writer.add_node(
        GraphNode(id="mbr_DEG", graph="member_context", type="Member", props={"name": "Deg"})
    )

    pipeline = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    resp = pipeline.run(
        RecommendationRequest(memberId="mbr_DEG", ask="zzz nonsense unmatched gibberish"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    assert resp.recommendation == DEGRADE_MSG and resp.workout == []

    # The store must remain clean: no empty-id / model-less nodes.
    read = store.read()
    assert not read.has_node(""), "degrade must not create a phantom empty-id node"
    # And a fresh traversal over the (shared) store must not raise.
    exercises = read.nodes_by_type("Exercise")
    assert exercises, "nodes_by_type must still work after a degrade run"

    # A second pipeline built on the SAME (post-degrade) store must construct and
    # run without KeyError('model') — proving the store wasn't poisoned.
    second = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    resp2 = second.run(
        # Graph-grounded ask (upper-body patterns survive Jordan's knee closure) so
        # a real plan synthesizes — proving the prior degrade left the store clean.
        RecommendationRequest(memberId=SEED_MEMBER, ask="upper body push and pull session"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    assert resp2.workout, "a real plan must still synthesize after a prior degrade run"


def test_empty_filter_recovers_not_degrades():
    """A member with NO conditions (empty closure) recovers to a real plan — the
    empty safety filter is the normal 'nothing to exclude' case, not an error."""
    store = load_graph()
    writer = store.write()
    writer.add_node(
        GraphNode(
            id="mbr_HEALTHY", graph="member_context", type="Member", props={"name": "Healthy"}
        )
    )
    assert global_contraindicated(store.read(), "mbr_HEALTHY") == set()

    resp = RecommendationPipeline(store, generator=DeterministicStubGenerator()).run(
        RecommendationRequest(memberId="mbr_HEALTHY", ask="full-body squat and press session"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    assert resp.workout, "empty-filter case must recover to a real plan"
    assert resp.recommendation != DEGRADE_MSG
    assert resp.safety.removedExerciseIds == []
    assert resp.filteredOut == []
