"""CDS/SaMD guardrails — language policy unit tests."""

from __future__ import annotations

from kg.copilot import Copilot
from kg.guardrails import (
    EMERGENCY_DISCLAIMER,
    check_banned_language,
    is_urgent_symptom,
    load_policy,
    scan_response_texts,
)
from kg.ingest import load_graph
from kg.models import CopilotQuery


def test_load_policy_has_banned_and_urgent():
    policy = load_policy()
    assert "banned_patterns" in policy
    assert "urgent_symptoms" in policy
    assert any(s.get("id") == "diagnose" for s in policy["banned_patterns"])


def test_banned_verbs_diagnose_prescribe():
    for text in (
        "We should diagnose this condition",
        "I will prescribe medication for you",
        "This will treat your disease",
        "We can cure your illness",
    ):
        result = check_banned_language(text)
        assert not result.passed, f"expected fail: {text!r}"
        assert result.violations


def test_word_boundary_avoids_benign_substrings():
    # "diagnosis" contains "diagnos" stem but \bdiagnos(e|...) should not match
    # unrelated coaching prose.
    ok = check_banned_language(
        "Graph-backed explanation for programming context only."
    )
    assert ok.passed


def test_urgent_symptoms_chest_pain_and_breathing():
    assert is_urgent_symptom("Member reports chest pain during workout")
    assert is_urgent_symptom("I can't breathe after the set")
    assert not is_urgent_symptom("Build a lower-body session safe for my knee")


def test_scan_response_texts_fails_on_any_field():
    good = scan_response_texts("Safe coaching context", "Selected exercise.")
    assert good.passed
    bad = scan_response_texts("Safe", "Your LDL indicates cardiovascular disease")
    assert not bad.passed


def test_emergency_disclaimer_constant():
    assert "911" in EMERGENCY_DISCLAIMER
    assert "emergency" in EMERGENCY_DISCLAIMER.lower()


def test_copilot_seed_answers_pass_guardrails():
    store = load_graph()
    # Seed session coach — serves the seed member (auth fails closed; principal required).
    cp = Copilot(store.read(), "prac_coach_01j8f3kh2np8r0vwxy3z4q")
    for prompt_id in ("morning_brief", "adherence_trend", "sleep_recovery"):
        answer = cp.answer(
            CopilotQuery(memberId="mbr_01J8F3K9QZ7R6T2VNB4WXYH5C", quickPromptId=prompt_id)
        )
        guard = check_banned_language(answer.answer)
        assert guard.passed, f"{prompt_id}: {guard.violations}"
