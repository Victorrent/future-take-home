# Phase 2 — Runtime gates

## Goal

Enforce the coaching boundary in the pipeline: urgent short-circuit, banned-language
degrade, LLM prompt hardening, copilot belt-and-suspenders scan.

## Build

1. **`runtime.py`**
   - Before graph invoke: if `is_urgent_symptom(ask)` → emergency response, persist run, END
   - After generate: scan recommendation + explanation claim texts; violation → degrade
2. **`generate.py`**
   - Prepend `COACHING_BOUNDARY_SYSTEM` to Anthropic system prompt
   - Post-LLM: scan raw text; raise `GuardrailViolation` if banned (caught → degrade)
3. **`copilot.py`**
   - After building answer: `check_banned_language(answer)`; on fail → thin safe fallback

## Acceptance criteria

- Chest-pain ask returns `EMERGENCY_DISCLAIMER`, empty workout, `thinContext=True`
- Banned language in assembled response triggers degrade (no fabricated workout)
- Normal knee-safe ask unaffected

## Files touched

- `src/kg/runtime.py`
- `src/kg/generate.py`
- `src/kg/copilot.py`
- `src/kg/guardrails.py`
