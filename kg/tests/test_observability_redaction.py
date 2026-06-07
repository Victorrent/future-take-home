"""Redacted observability spans for the LangGraph runtime."""

from __future__ import annotations

import json

from kg.generate import DeterministicStubGenerator
from kg.ingest import load_graph
from kg.models import RecommendationRequest
from kg.observability import ALLOWLIST_KEYS, CapturingTracer, build_span
from kg.runtime import RecommendationPipeline

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"
PRACTITIONER = "prac_coach_sam"
ROLE = "role_coach"


def _serialized(span: dict[str, object]) -> str:
    return json.dumps(span, sort_keys=True)


def test_build_span_drops_non_allowlisted_scalar_pii() -> None:
    span = build_span(
        "resolve",
        {
            "runId": "run_redaction_scalar",
            "status": "ok",
            "user": "Jordan Rivera",
            "age": 41,
            "sex": "female",
        },
    )

    serialized = _serialized(span)

    assert span == {"runId": "run_redaction_scalar", "node": "resolve", "status": "ok"}
    assert "Jordan Rivera" not in serialized
    assert "41" not in serialized
    assert "female" not in serialized


def test_build_span_drops_root_level_dict_values() -> None:
    span = build_span(
        "retrieve",
        {
            "runId": "run_redaction_root_dict",
            "blood_panel": {
                "hdl": 39,
                "ldl": 181,
                "notes": "borderline lipid result",
            },
        },
    )

    serialized = _serialized(span)

    assert span == {"runId": "run_redaction_root_dict", "node": "retrieve"}
    assert "hdl" not in serialized
    assert "39" not in serialized
    assert "ldl" not in serialized
    assert "181" not in serialized
    assert "borderline lipid result" not in serialized


def test_build_span_drops_nested_dict_member_content() -> None:
    span = build_span(
        "generate",
        {
            "runId": "run_redaction_nested",
            "status": "ok",
            "profile": {
                "user": "Jordan Rivera",
                "conditions": {
                    "diagnosis": "left knee injury",
                    "severity": "moderate",
                },
            },
        },
    )

    serialized = _serialized(span)

    assert span == {"runId": "run_redaction_nested", "node": "generate", "status": "ok"}
    assert "Jordan Rivera" not in serialized
    assert "left knee injury" not in serialized
    assert "moderate" not in serialized


def test_build_span_drops_list_of_dict_member_content() -> None:
    span = build_span(
        "persist",
        {
            "runId": "run_redaction_list",
            "contraindicated_count": 2,
            "messages": [
                {"from": "Jordan Rivera", "body": "My left knee hurts"},
                {"from": "coach", "body": "Avoid deep knee flexion"},
            ],
        },
    )

    serialized = _serialized(span)

    assert span == {
        "runId": "run_redaction_list",
        "node": "persist",
        "contraindicated_count": 2,
    }
    assert "Jordan Rivera" not in serialized
    assert "My left knee hurts" not in serialized
    assert "Avoid deep knee flexion" not in serialized


def test_build_span_fails_closed_without_known_originals() -> None:
    span = build_span(
        "resolve",
        {
            "runId": "run_default_deny",
            "memberId": SEED_MEMBER,
            "ask": "Build me a lower-body session that's safe for my knee",
            "promptText": "Jordan Rivera needs knee-safe programming",
            "candidateExercises": ["ex_bodyweight_squat"],
        },
    )

    serialized = _serialized(span)

    assert span == {"runId": "run_default_deny", "node": "resolve"}
    assert set(span) <= ALLOWLIST_KEYS
    assert SEED_MEMBER not in serialized
    assert "lower-body" not in serialized
    assert "Jordan Rivera" not in serialized
    assert "ex_bodyweight_squat" not in serialized


def test_pipeline_emits_redacted_spans_for_executed_nodes() -> None:
    tracer = CapturingTracer()
    pipeline = RecommendationPipeline(
        load_graph(),
        generator=DeterministicStubGenerator(),
        tracer=tracer,
    )

    # Graph-grounded ask so the pipeline runs THROUGH the generate node (a
    # knee-SAFE lower-body ask is vector-only for Jordan and degrades, skipping it).
    response = pipeline.run(
        RecommendationRequest(
            memberId=SEED_MEMBER,
            ask="upper body push and pull session",
            timeWindowMin=50,
        ),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )

    assert response.runId
    spans_by_node: dict[str, list[dict[str, object]]] = {}
    for span in tracer.spans:
        spans_by_node.setdefault(str(span.get("node")), []).append(span)

    for node in ("resolve", "retrieve", "generate", "persist"):
        assert spans_by_node[node], f"missing observability span for {node}"

    assert len(tracer.spans) >= 4
    for span in tracer.spans:
        assert span["runId"] == response.runId
        assert set(span) <= ALLOWLIST_KEYS
        assert not any(isinstance(value, dict | list | tuple | set) for value in span.values())

    serialized = _serialized({"spans": tracer.spans})
    assert "Jordan Rivera" not in serialized
    assert SEED_MEMBER not in serialized
    assert "upper body" not in serialized
    assert "push and pull" not in serialized
    assert "ex_bodyweight_squat" not in serialized
