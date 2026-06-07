# Phase 3 — Tests

## Goal

Hermetic tests proving guardrails behavior; urgent short-circuit integration.

## Build

1. `tests/test_guardrails.py` — policy load, banned verbs, word boundaries, urgent symptoms
2. `tests/test_urgent_short_circuit.py` — chest pain ask → emergency template, no exercises
3. Copilot sample strings pass `check_banned_language`

## Acceptance criteria

- `uv run pytest -q` all green
- Word boundary: "diagnosis" matches; "diagnostic imaging context" does not false-positive on benign substrings where policy uses `\b` anchors
- Urgent test asserts zero exercise IDs in response

## Files touched

- `tests/test_guardrails.py`
- `tests/test_urgent_short_circuit.py`
