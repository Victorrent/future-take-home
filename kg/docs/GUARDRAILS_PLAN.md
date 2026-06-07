# Guardrails implementation plan (CDS/SaMD boundary)

Full task plan for the wellness/coaching product boundary pack. Phases 0–5 are
ordered for incremental delivery; each phase has a spec under `kg/docs/`.

## Intended use

Coach-facing exercise programming, member operational context (adherence, sleep,
engagement), and graph-backed explanations.

## Prohibited scope

Diagnose, prescribe, treat, cure, prevent disease; medication start/stop;
emergency triage authority; standalone lab interpretation as medical verdict.

## Execution order

| Phase | Name | Depends on | Primary deliverable |
|-------|------|------------|---------------------|
| 0 | Policy foundation | — | `PRODUCT_BOUNDARY.md`, `LANGUAGE_POLICY.yaml` |
| 1 | Disclosure | 0 | API/UI disclaimers, `productDisclaimer` field |
| 2 | Runtime gates | 0, 1 | `guardrails.py`, runtime urgent short-circuit, generate prompt |
| 3 | Tests | 2 | `test_guardrails.py`, `test_urgent_short_circuit.py` |
| 4 | Biomarkers | 0 | Phase spec + biomarker banned patterns; ingest status documented |
| 5 | Observability | 2 | Gate outcomes in spans, eval checklist |

## Phase summaries

### Phase 0 — Policy foundation
- Canonical boundary doc + machine-readable language policy.
- **DoD:** reviewers can read `PRODUCT_BOUNDARY.md` and run `check_banned_language` against sample strings.

### Phase 1 — Disclosure
- Constant disclaimer on API responses; UI banner + footer.
- **DoD:** every `/recommend` and `/copilot` response includes `productDisclaimer`; UI shows non-regulatory coaching notice.

### Phase 2 — Runtime gates
- Urgent symptom → emergency template (no workout).
- Post-generation banned-language check → degrade (same path as safety gate fail).
- Anthropic system prompt extended with coaching boundary.
- Copilot answers scanned belt-and-suspenders.
- **DoD:** chest-pain ask returns emergency disclaimer; banned LLM output degrades.

### Phase 3 — Tests
- Unit tests for policy loader, word boundaries, urgent detection, copilot samples.
- Integration test: urgent short-circuit, no exercises.
- **DoD:** `uv run pytest -q` green.

### Phase 4 — Biomarkers
- `data/member-context.json` includes resting HR, HRV, sleep, blood panel, DEXA.
- Ingest today: sleep series → `SleepSummary` only; labs/DEXA/HR/HRV **not yet ingested**.
- Any future surface must be descriptive + coach-framed per `health-labs.md`.
- **DoD:** biomarker banned patterns in YAML; `PHASE_4_BIOMARKERS.md` documents ingest gap.

### Phase 5 — Observability
- Emit `guardrail_passed`, `guardrail_violations`, `urgent_short_circuit` on spans.
- **DoD:** evaluators can grep traces for gate outcomes.

## Definition of done (program-level)

Program-level done criteria are enforced by the test suite — the spec oracle
(`tests/test_assessment_oracle.py`) and the guardrail / redaction tests.

## Files touched (summary)

| Area | Files |
|------|-------|
| Docs | `kg/docs/*.md`, `kg/docs/LANGUAGE_POLICY.yaml` |
| Runtime | `src/kg/guardrails.py`, `runtime.py`, `generate.py`, `copilot.py` |
| API | `api/main.py`, `src/kg/models.py` |
| UI | `web/index.html` |
| Tests | `tests/test_guardrails.py`, `tests/test_urgent_short_circuit.py`, optional `test_biomarker_policy.py` |
| Project | `README.md`, `DECISIONS.md` |
