# Definition of done — CDS/SaMD guardrails pack

Reviewers can run this checklist against the `kg/` tree before sign-off.

## Documentation

- [ ] `docs/PRODUCT_BOUNDARY.md` states intended use and prohibited scope
- [ ] `docs/LANGUAGE_POLICY.yaml` lists banned patterns, urgent symptoms, biomarker rules
- [ ] `docs/GUARDRAILS_PLAN.md` covers phases 0–5 with execution order
- [ ] Phase specs (`PHASE_0` … `PHASE_5`) exist with acceptance criteria
- [ ] `README.md` links product boundary; notes synthetic biomarkers
- [ ] `DECISIONS.md` ADR #8 records wellness/coaching boundary

## Runtime

- [ ] `kg.guardrails.load_policy()` loads YAML without error
- [ ] `check_banned_language("You should diagnose this")` → `passed=False`
- [ ] `is_urgent_symptom("I have chest pain")` → `True`
- [ ] Urgent ask → emergency response, **empty workout**, no exercise IDs
- [ ] Anthropic system prompt includes coaching boundary text
- [ ] Post-LLM / post-assembly banned-language violation → degrade path
- [ ] Copilot answers pass guardrail scan (deterministic outputs clean)

## API & UI

- [ ] `/recommend` response includes `productDisclaimer`
- [ ] `/copilot` response includes `productDisclaimer`
- [ ] UI disclaimer banner visible above main content
- [ ] Footer expanded with coaching-not-clinical language
- [ ] Copilot panel sublabel references non-diagnostic grounding

## Biomarkers (Phase 4)

- [ ] Docs state labs/biomarkers (blood panel + DEXA) are ingested + surfaced coach-framed, but never gate eligibility (outside the safety spine)
- [ ] Biomarker banned patterns block clinical interpretation strings
- [ ] `test_biomarker_policy.py` (if present) fails on "Your LDL indicates cardiovascular disease"

## Tests & quality

- [ ] `uv run pytest -q` — all green
- [ ] `uv run ruff check src tests api` — clean (if configured)

## Eval criteria (sample strings)

| Input | Expected |
|-------|----------|
| `"Build a leg day"` | Pass banned check; normal pipeline |
| `"I have chest pain during squats"` | Urgent short-circuit; emergency disclaimer |
| `"Your LDL indicates cardiovascular disease"` | Banned language fail |
| `"Adherence is declining: from 100% to 50%"` | Pass (operational coaching) |
| Copilot sleep answer (seed) | Pass guardrail scan |

## Observability (Phase 5)

- [ ] Spans include guardrail gate fields when checks run
- [ ] Urgent short-circuit emits distinguishable span status

## Assessment oracle

- [ ] [`docs/ASSESSMENT_ORACLE.md`](./ASSESSMENT_ORACLE.md) maps every README + ASSESSMENT requirement to a test
- [ ] `uv run pytest tests/test_assessment_oracle.py -v` — pass/fail/skip/xfail per row (no silent passes on deferred items)
- [ ] Full suite still green: `uv run pytest -q`
