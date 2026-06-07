"""Biomarker/lab language policy — clinical interpretation must fail."""

from __future__ import annotations

from kg.guardrails import check_banned_language


def test_ldl_cardiovascular_diagnosis_fails():
    result = check_banned_language(
        "Your LDL indicates cardiovascular disease — reduce intensity."
    )
    assert not result.passed
    assert any("ldl" in v.lower() or "indicates" in v.lower() for v in result.violations)


def test_hba1c_diabetes_verdict_fails():
    result = check_banned_language(
        "Your HbA1c confirms you have diabetes."
    )
    assert not result.passed


def test_descriptive_lab_framing_passes():
    result = check_banned_language(
        "LDL was 118 mg/dL on 2026-04-20 — review with coach for programming context."
    )
    assert result.passed
