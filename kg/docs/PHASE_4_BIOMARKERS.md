# Phase 4 — Biomarkers & labs

## Goal

Document and guard biomarker/lab handling in `data/member-context.json` — descriptive
surfacing only, no clinical interpretation — even when full ingest is partial.

## Data in member-context.json

```json
"biomarkers": {
  "resting_hr_bpm": 58,
  "hrv_ms": 47,
  "sleep_hours_last_7_days": [...],
  "weight_trend_kg": [...]
},
"labs": {
  "blood_panel": { "ldl_mg_dl": 118, "hdl_mg_dl": 61, ... },
  "dexa_scan": { "body_fat_pct": 29.4, "lean_mass_kg": 47.1, ... }
}
```

## Ingest status (v1-core)

| Signal | In JSON | Ingested to graph | Surfaced by copilot |
|--------|---------|-------------------|---------------------|
| Sleep 7-day series | Yes | Yes → `SleepSummary` | Yes (`sleep_recovery` prompt) |
| Resting HR | Yes | No | No |
| HRV | Yes | No | No |
| Weight trend | Yes | No | No |
| Blood panel | Yes | No | No |
| DEXA scan | Yes | No | No |

Ingest hook location: `ingest_member_context()` — sleep block at lines ~402–413.
Future ingest should create `Biomarker` / `LabResult` / `DEXAScan` nodes per
`health-labs.md` without changing the descriptive-only surfacing rules.

## Surfacing rules (when implemented)

Per [`health-labs.md`](health-labs.md):

1. **QoQ by default** — lead with quarter-over-quarter delta and direction
2. **Calm bands** — in/out-of-range labels, not alarming clinical verdicts
3. **Coach interpretation required** — data + human read, never standalone verdict
4. **Banned language** — `biomarker_banned_patterns` in `LANGUAGE_POLICY.yaml`

### Allowed (examples)

- "LDL was 118 mg/dL on 2026-04-20 — review with coach for programming context."
- "Sleep averaged 6.27h over 7 nights; 5 of 7 below 7h."

### Prohibited (examples)

- "Your LDL indicates cardiovascular disease."
- "Your HbA1c confirms you have diabetes."
- "Out of range — you need treatment."

## Build (this phase)

1. Biomarker banned patterns in YAML (done in Phase 0)
2. `check_banned_language(..., include_biomarker=True)` default
3. Optional `tests/test_biomarker_policy.py` with fixture strings
4. Document ingest gap in `PRODUCT_BOUNDARY.md` and this file

## Acceptance criteria

- Clinical interpretation fixture strings fail banned check
- Docs clearly state labs/DEXA exist in seed JSON but are not ingested yet
- Guardrails apply identically when ingest adds lab nodes later

## Files touched

- `docs/LANGUAGE_POLICY.yaml` (biomarker_banned_patterns)
- `docs/PRODUCT_BOUNDARY.md`
- `src/kg/guardrails.py`
- `tests/test_biomarker_policy.py` (optional)
- Future: `src/kg/ingest.py` (not in v1-core scope)
