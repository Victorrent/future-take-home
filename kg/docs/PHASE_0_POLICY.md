# Phase 0 — Policy foundation

## Goal

Establish the canonical non-regulatory coaching boundary and machine-readable
language policy before runtime wiring.

## Build

1. `docs/PRODUCT_BOUNDARY.md` — intended use, prohibited scope, terminology
2. `docs/LANGUAGE_POLICY.yaml` — banned/preferred phrases, urgent keywords
3. `docs/GUARDRAILS_PLAN.md` — full phased plan
4. `src/kg/guardrails.py` — loader + `GuardrailResult` + check functions

## Acceptance criteria

- Policy YAML parses via `load_policy()`
- `check_banned_language` catches diagnose/prescribe/treat/cure patterns
- `is_urgent_symptom` matches chest pain, can't breathe, etc.
- `EMERGENCY_DISCLAIMER` and `COACHING_BOUNDARY_SYSTEM` constants defined

## Files touched

- `docs/PRODUCT_BOUNDARY.md`
- `docs/LANGUAGE_POLICY.yaml`
- `docs/GUARDRAILS_PLAN.md`
- `src/kg/guardrails.py`
