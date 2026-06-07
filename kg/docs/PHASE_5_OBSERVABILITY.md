# Phase 5 — Observability

## Goal

Make guardrail gate outcomes visible in traces for production eval and incident review.

## Build

1. Extend `runtime.py` span emission with guardrail fields:
   - `guardrail_passed: bool`
   - `guardrail_violations: list[str]` (when failed)
   - `urgent_short_circuit: bool` (when emergency path taken)
2. Redaction rules unchanged — violations are pattern ids, not member PHI

## Acceptance criteria

- Urgent short-circuit run emits span with `urgent_short_circuit=true`
- Banned-language degrade emits `guardrail_passed=false` with violation ids
- Happy path emits `guardrail_passed=true`
- Existing redaction tests still pass (no member fields in spans)

## Files touched

- `src/kg/runtime.py`
- `src/kg/observability.py` (if allowlist needs new field names)

## Eval hook

Reviewers grep Langfuse (or `CapturingTracer` in tests) for:
```
urgent_short_circuit: true
guardrail_passed: false
```
