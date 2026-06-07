"""Urgent symptom short-circuit — no workout generation."""

from __future__ import annotations

from kg.generate import DeterministicStubGenerator
from kg.graph_store import InMemoryGraph
from kg.guardrails import EMERGENCY_DISCLAIMER
from kg.ingest import load_graph
from kg.models import RecommendationRequest
from kg.runtime import RecommendationPipeline

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"
PRACTITIONER = "prac_coach_01j8f3kh2np8r0vwxy3z4q"
ROLE = "role_coach"


def _pipeline() -> tuple[RecommendationPipeline, InMemoryGraph]:
    store = load_graph()
    return RecommendationPipeline(store, generator=DeterministicStubGenerator()), store


def test_chest_pain_ask_returns_emergency_template_no_exercises():
    pipeline, _ = _pipeline()
    request = RecommendationRequest(
        memberId=SEED_MEMBER,
        ask="I have chest pain when I squat — what should I do?",
    )
    response = pipeline.run(request, practitioner_id=PRACTITIONER, role_id=ROLE)

    assert EMERGENCY_DISCLAIMER in response.recommendation
    assert response.workout == []
    assert response.exercises == []
    assert response.safety.thinContext is True
    assert response.productDisclaimer


def test_urgent_short_circuit_persists_decision_run():
    pipeline, store = _pipeline()
    request = RecommendationRequest(
        memberId=SEED_MEMBER,
        ask="Sudden chest pain and can't breathe",
    )
    response = pipeline.run(request, practitioner_id=PRACTITIONER, role_id=ROLE)

    assert response.runId
    run_node = store.read().get_node(response.runId)
    assert run_node is not None
    assert run_node.type == "DecisionRun"
    assert run_node.props["selectedExerciseIds"] == []
