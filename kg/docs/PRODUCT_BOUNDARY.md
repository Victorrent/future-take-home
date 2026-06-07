# Product boundary — non-regulatory coaching

**Status:** canonical for the Future KG coaching platform (v1-core).

Future is a **coach-facing wellness and exercise programming** product. It is **not**
Clinical Decision Support (CDS) software and **not** Software as a Medical Device
(SaMD) for diagnosis, treatment, or emergency triage.

## Intended use

| In scope | Out of scope |
|----------|--------------|
| Injury-safe exercise selection from graph traversal | Diagnosing medical conditions |
| Coach operational context (adherence, sleep, engagement) | Prescribing or changing medications |
| Graph-backed explanations of why exercises were included/excluded | Treating, curing, or preventing disease |
| Descriptive biomarker/lab trends for coach review | Standalone lab interpretation as a medical verdict |
| Movement constraints for programming | Emergency triage or "you are having a heart attack" authority |

## Terminology

- **Clinical ontologies** (SNOMED CT, OPE, COPPER): terminology alignment for graph
  nodes — not a clinical diagnosis layer.
- **Graph `Condition` node**: a **movement constraint** derived from member injury
  notes (e.g. "avoid deep knee flexion under load") — **not** a stored diagnosis.
- **Contraindication closure**: deterministic exercise exclusion for programming
  safety — distinct from clinical contraindication in an EHR.

## Biomarker and lab data

Seed data in `data/member-context.json` includes:

- **Biomarkers:** resting HR, HRV, sleep hours (7-day series), weight trend
- **Labs:** blood panel (LDL, HDL, triglycerides, HbA1c, vitamin D, ferritin, CRP)
- **DEXA:** body composition scan

**Ingest status (v1-core):** only the sleep series is ingested into the graph as
`SleepSummary` (via `biomarkers.sleep_hours_last_7_days`). Blood panel, DEXA,
resting HR, HRV, and weight trend exist in JSON but are **not yet ingested or
surfaced** by the copilot or recommendation pipeline.

**When surfaced (current or future):**

1. **Descriptive only** — values, QoQ deltas, in/out-of-range bands as calm labels.
2. **Coach-framed** — pair data with coach interpretation; never a standalone verdict.
3. **No CDS verbs** — banned patterns in `LANGUAGE_POLICY.yaml` block "indicates
   cardiovascular disease", "you have diabetes", medication directives, etc.
4. Follow patterns in [`health-labs.md`](health-labs.md).

## Urgent symptoms

If a coach ask describes possible emergency symptoms (chest pain, can't breathe,
stroke signs, etc.), the runtime **short-circuits** with `EMERGENCY_DISCLAIMER` and
does **not** generate a workout. This is a safety UX guardrail, not emergency medicine.

## Regulatory posture (engineering)

- Language policy enforced at runtime (`kg.guardrails`).
- API responses carry `productDisclaimer`.
- UI shows a persistent coaching-not-clinical notice.
- Evaluators run checklist in `DEFINITION_OF_DONE.md`.

## Related docs

- [GUARDRAILS_PLAN.md](./GUARDRAILS_PLAN.md)
- [LANGUAGE_POLICY.yaml](./LANGUAGE_POLICY.yaml)
- [PHASE_4_BIOMARKERS.md](./PHASE_4_BIOMARKERS.md)
