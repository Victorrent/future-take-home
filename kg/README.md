# Future KG Coaching — graph-grounded, injury-safe workout generation

**For the coach:** ask in plain English, get an injury-safe plan in seconds where every inclusion *and* exclusion audits to a graph edge — on the seed knee case the closure deterministically rules out **28 of 50** exercises before the model sees anything.

A coach-facing service that generates **personalized, injury-safe** workouts where **safety is a
deterministic graph traversal, not a prompt instruction**. A coach's free-text ask is resolved onto
canonical graph concepts, unsafe exercises are excluded by walking the graph, and every
recommendation (and exclusion) traces back to a concrete graph path.

> **Status: v1.1.** Deterministic safety-from-traversal, the 3-pass resolver, **equipment filtering +
> regression-ladder substitution + an interactive equipment selector**, GraphRAG retrieval, the LangGraph
> runtime, an explicit provenance subgraph, redacted observability, CDS/SaMD guardrails, a **grounded coach
> copilot with live charts**, a **4-member caseload + switcher** (anti-IDOR), and a Future-brand coach
> dashboard are **built and tested (208 passing)**. See [What's built vs. deferred](#whats-built-vs-deferred).

## Quickstart — run locally

**Prereq:** [`uv`](https://docs.astral.sh/uv/) (it provisions Python 3.11+ itself); **Docker** only for the full-stack path.

```bash
# One command — hermetic demo: in-memory graph, mock auth, no keys. Runs from any folder.
./local_startup.sh                              # → http://localhost:8000

# …or the explicit equivalents it wraps:
uv run uvicorn api.main:app --reload            # no Docker (exactly what the script runs)
cp .env.example .env && docker compose up       # full stack: Neo4j + API + UI  (or: ./local_startup.sh --docker)

# Tests
uv run pytest -q                                # 208 passing
```

## Product boundary (non-regulatory coaching)

Future KG coaching is **coach-facing wellness and exercise programming** — not Clinical Decision
Support (CDS) or Software as a Medical Device (SaMD). The platform does not diagnose, prescribe,
treat, cure, or prevent disease; it does not perform emergency triage or standalone lab
interpretation.

- **Canonical boundary:** [`docs/PRODUCT_BOUNDARY.md`](./docs/PRODUCT_BOUNDARY.md)
- **Language policy:** [`docs/LANGUAGE_POLICY.yaml`](./docs/LANGUAGE_POLICY.yaml)
- **Guardrails plan:** [`docs/GUARDRAILS_PLAN.md`](./docs/GUARDRAILS_PLAN.md)

**Biomarkers in seed data:** the member profiles include synthetic resting HR, HRV, sleep, blood panel,
and DEXA values. **Adherence, sleep, workout sessions, churn signals, and lab/biomarker results are
ingested** into the member-context graph (driving the copilot + charts). Blood panel + DEXA are surfaced
**descriptively and coach-framed** (`_answer_labs` — QoQ, calm bands) but stay **outside the
safety/eligibility spine** — they never gate exercise selection. Any future lab surface must be **descriptive and coach-framed only** — see
[`docs/PHASE_4_BIOMARKERS.md`](./docs/PHASE_4_BIOMARKERS.md).

Urgent symptoms in a coach ask (e.g. chest pain) short-circuit to an emergency disclaimer with **no
workout generation**. API responses include `productDisclaimer`.

## Architecture

```mermaid
flowchart LR
  ASK["Coach ask + time window"] --> RES["3-pass resolver<br/>exact→fuzzy→embedding + ABSTAIN"]
  RES --> RET["GraphRAG retrieval<br/>graph traversal + vector"]
  KG[("Neo4j — two logical subgraphs<br/>movement_clinical · member_context")] --> RET
  SAFE["Deterministic safety closure<br/>Condition→pattern/joint ∪ bilateral ∪ part-of"] --> RET
  KG --> SAFE
  RET --> GEN["Generate (LangGraph node)<br/>structured workout"]
  GEN -->|thin ctx / LLM down| DEG["Degrade: graph-filtered partial<br/>never fabricate"]
  GEN --> PERSIST["Persist DecisionRun + ProvenanceDecision"]
  PERSIST --> API["FastAPI /recommend"]
  DEG --> API
  API --> UI["Single-page coach UI"]
  RUNTIME["LangGraph StateGraph<br/>resolve→retrieve→generate→persist (+degrade/retry)"] -.->|owns control flow| GEN
  API -.->|redacted spans keyed to runId| LF["Langfuse (self-host, profile)"]
```

**The graph does the real work.** The LLM only synthesizes from a slice that has *already* been
safety-filtered; it cannot reintroduce a contraindicated exercise (the closure is re-asserted at
generation). Explanation quality is bounded by graph coverage, not model creativity — exactly what you
want for a safety-critical feature.

## Architecture & tech choices (and why)

| Choice | Why | Tradeoff |
|---|---|---|
| **Single Neo4j property graph, two logical subgraphs** | Deterministic traversal for safety + provenance maps to node-relationship-paths; one store, no cross-DB joins | Less RDF-native tooling than a triple store |
| **In-memory graph for tests; Neo4j as a swappable adapter** | Hermetic, fast TDD with no live DB; `graph_store_neo4j.py` implements the same `Read/Write` protocols | Two impls of the protocol |
| **Single-vendor Claude** (Sonnet generate / Haiku cheap nodes); **local TF-IDF embeddings** | One BAA surface, eval-stable, zero egress; no cross-cloud failover | Lower embedding quality than a hosted model (de-risked: a weak match → resolver *abstains*, never mis-resolves) |
| **LangGraph** as the deterministic StateGraph runtime | Explicit nodes + conditional/retry edges = control flow you own; determinism + retry-the-node | A dependency over a hand-rolled loop |
| **Langfuse (self-host) over LangSmith** | MIT/open-core, stack-agnostic, data-sovereign; redacted traces keyed to `runId` | One more plane to run |
| **PoLP: read-only retrieval vs. write-only persistence** | Assume-breach control plane; the graph proves *what*, the control plane constrains *who* | — |

The graph owns **concept resolution, deterministic safety, and provenance**; the LLM owns
**orchestration and synthesis** — never the safety decision.

## Showing observability & live LLM

The default request path is **hermetic and reproducible**: a deterministic generator builds the
(graph-grounded, injury-safe) workout and spans are captured in-memory — so a reviewer needs **zero
cloud credentials**. The production-realism paths are built, tested, and **enabled by env** (no code
change), each fail-closed to the hermetic default when its env is absent.

**Observability (Langfuse, redacted).** Spans cross a **default-deny** boundary — only allowlisted
scalar fields (`runId`, `node`, `latency_ms`, `model_id`, `contraindicated_count`, gate/guardrail
outcomes) are emitted; member data structurally cannot leak (`kg/src/kg/observability.py`,
`tests/test_observability_redaction.py`).

```bash
# Prove the redaction boundary without any infra:
uv run pytest tests/test_observability_redaction.py -q

# Live spans in the Langfuse UI (http://localhost:3000, seeded from LANGFUSE_INIT_*):
docker compose --profile observability up
#   LANGFUSE_PUBLIC_KEY in .env wires the API tracer (LangfuseTracer); run a recommendation,
#   then watch the redacted per-node spans. Unset → in-memory CapturingTracer (no export).
```

**Live LLM (Claude via Amazon Bedrock).** `BedrockGenerator` authenticates through the standard AWS
credential chain (`aws sso login` / IAM role) — **no Anthropic/OpenRouter key** (those have no code
path). Safety/provenance are identical to the stub; the model only authors the workout prose.

```bash
aws sso login                              # AWS creds in the standard chain
export KG_LIVE_LLM=1 AWS_REGION=us-east-1  # opt in; BEDROCK_MODEL_ID overrides the model
uv run uvicorn api.main:app                # /recommend now generates via Claude; unset → stub
```

## How AI was used to build this

Built with Claude (Opus orchestration, Sonnet for slice implementation) under a strict **TDD loop —
red → green → cross-model gate**: the builder writes the failing test; an **independent model** is the
oracle. Safety/quality were verified by mutation-testing the critical paths; the **secrets/redaction
gate ran on Gemini** (it caught a real allowlist leak that the builder's own tests passed), and the
**threat/PoLP review runs on GPT/Codex** — a different model than the builder, which catches what the
builder rationalizes. Slices were parallelized along the frozen typed seam.

## How we'd evaluate this in production

**Metrics (the ones that matter):**
- **Contraindicated-leak rate — target 0.** Every `/recommend` output is checked against the closure;
  a single leak is a page. (Today: re-asserted at generation + provenance-audited.)
- **Resolver abstain rate & precision** — abstains are safe; silent mis-resolves are not. Track the
  ambiguous/unresolved share and sample for correctness.
- **Grounding mode** — every recommendation carries a `relevanceMode` (`graph_grounded` /
  `strong_vector` / `thin`) derived from the **post-filter** `graphCandidateCount` (surviving safe
  candidates) and `topVectorScore` — never the *attempted* `graphHops`. **Only `graph_grounded`
  auto-ships a plan** (`thinContext=false`); a `strong_vector` slice still surfaces its safe candidates
  but flagged for the coach to review and finalize (`thinContext=true`, not graph-selected); a weak
  vector-only slice (top < 0.30) degrades to empty manual review. A rising `strong_vector`/`thin`
  share is the graph-coverage signal to watch.
- **Latency p50/p95 ≤ ~5s** end-to-end (measured, not modeled).
- **Redaction-leak rate — 0** member fields in traces/logs (allowlist + fail-closed; spot-scanned).

**Failure modes & handling:** no surviving safe graph candidate + only weak vector matches
(`relevanceMode=thin`) → **degrade** to a graph-filtered partial + "manual review" (never fabricate); a
strong vector-only match still surfaces its safe candidates but **flagged for the coach to review and
finalize** (`thinContext=true`, not graph-selected) — never auto-shipped as a graph-grounded plan; LLM
unavailable → same degrade (no cross-cloud failover); ambiguous ask →
resolver **abstains** and asks; prompt-injection in member free-text → **cannot** flip safety (the
decision is graph-edge-derived, free-text is quarantined).

**Safety monitoring:** the safety closure is deterministic and re-asserted at generation; every run
persists a `DecisionRun` + `ProvenanceDecision` subgraph (auditable in-graph, not just logged);
observability is **redacted** and keyed to `runId` so an incident is traceable without exposing PHI.

## Examples

### Example 1 — injury case (real output)

**Ask:** *"30-minute lower-body session, avoid aggravating her left knee"* (member: Jordan Rivera,
recovering left-knee injury).

The deterministic closure excludes **28 of 50** exercises — everything contraindicated by the knee
Condition (squat / split-squat / lunge / step-up / plyometric patterns) **plus** their bilateral pairs
**plus** everything stressing the knee or its lower-body region — and selects **12** knee-safe options:

```
recommendation : "Personalized, injury-safe session built from graph-filtered candidates."
runId          : run_c71d37927cdf49be
selected       : Push-Up to Knee-Drive · Alternating Low Plank to Side Plank · Single-Arm Lat Pull-Down
                 · Chest-Supported Incline Row · Alternating DB Decline Bench Press · Bench-Supported YTI …
safety.removed : 28   (thinContext: false)
filtered (why) : "Kettlebell Goblet Cyclist Squat" — contraindicated by the deterministic closure
                 "Alternating Dumbbell Racked Crossback Lunge" — contraindicated by the closure
explanation    : 40 graph-backed claims, e.g.
   "Selected 'Push-Up to Knee-Drive' — survived the global contraindication closure, grounded in the graph"
      supportedBy: Push-Up to Knee-Drive -USES_PATTERN-> upper push - horizontal
```

Every selection and every exclusion carries a non-empty **GraphPath** — a coach's "why?" resolves to a
concrete graph relationship, not LLM rationalization.

### Example 2 — limited equipment (real output)

**Context:** Jordan owns dumbbells, a kettlebell, a flat bench, a band, and a yoga mat — **no barbell**,
no rack, no machines. Every exercise whose `REQUIRES` set isn't a subset of what she owns is dropped,
and — for ask-relevant ones — substituted **down the load ladder** (barbell → dumbbell/kettlebell →
bodyweight) by **same movement pattern**, staying equipment-eligible *and* injury-safe:

```
DROP  "Barbell Decline Bench Press"  (requires barbell, plate, rack, decline bench — unavailable)
  ->  "Dumbbell Neutral-Grip Bench Press"  (requires dumbbell + flat bench — owned)
      same movement pattern · equipment-eligible · injury-safe (composes with the closure)

barbell exercises still eligible for Jordan: 0      (the availability filter holds)
```

The substitution is **deterministic graph traversal** — `required ⊆ owned`, shared `USES_PATTERN`,
ranked to scale down only as far as necessary — never a prompt. When the ladder is exhausted (e.g. a
member with no equipment whose only same-pattern option is contraindicated), it **states the limit**
rather than fabricate. This encodes the Athlean-X / Squat-University regression idea as graph edges;
the planned extension is a travel/hotel **environmental-object** layer (chairs/towels/walls as
capability-bearing objects with safety state) — see [DECISIONS.md](./DECISIONS.md).

### Example 3 — multi-member caseload + interactive equipment

One coach, a four-member caseload with distinct injuries and gear — the safety closure and equipment
filter differ per member, deterministically:

| Member | Injury | Closure excludes | Barbell? |
|---|---|---|---|
| Jordan | left knee | 28 / 50 | no → barbell lifts substituted |
| Alicia | right shoulder | 30 / 50 | yes → barbell lifts eligible |
| Caleb | left shin | 28 / 50 | no |
| Miles | right ankle | 28 / 50 | yes |

`GET /members` is **caseload-scoped** (a coach only sees members they serve; an off-caseload pull is a
generic 403 with zero PHI), and the generator's **equipment selector** lets the coach uncheck gear for a
session — drop Alicia's barbell and the plan re-substitutes live, never reintroducing a contraindicated
exercise (the override composes with the safety closure).

## What's built vs. deferred

**Built (v1-core):** two-subgraph schema + ingestion · deterministic safety closure (mutation-proven) ·
3-pass resolver + abstain (mutation-proven) · **equipment filtering + regression-ladder substitution** ·
GraphRAG retrieval (graph+vector) · **Hybrid grounding policy** (graph-only auto-ship; post-filter
`graphCandidateCount` + 0.30 vector floor → `relevanceMode`; vector-only surfaced for coach review, not
shipped) · **duration-aware sizing** (time window → main count + per-move
volume) · LangGraph runtime (degrade + retry) · generation +
`DecisionRun`/`ProvenanceDecision` persistence · ontology/SKOS grounding (SNOMED/OPE/COPPER) ·
GraphPath-backed explanations · redacted Langfuse observability · **CDS/SaMD guardrails pack** ·
**grounded coach copilot** (quick-prompts + deterministic free-text intent router) · **live charts**
(adherence/sleep/engagement from `GET /series`) · **recovery & biometrics card** (HRV / resting HR /
DEXA / sleep — walked + coach-framed) · **GLP-1 / medication context** (`Medication` +
`TAKES_MEDICATION`; an active med grounds a coach-framed brief task) · **multi-member caseload + switcher** (4 members,
caseload-scoped, anti-IDOR) · **interactive equipment selector** (live re-substitution) · Future-brand
coach dashboard (REST + single-page UI).

**Deferred (documented, not built):** the travel/hotel **environmental-object** layer (chairs/towels/
walls + affordances + safety state) · biomarker/lab **reasoning that gates eligibility** (labs are
ingested + surfaced descriptively, but never drive exercise selection) · the FHIR coach/role/cert layer · full per-role `RoleScope` PoLP · same-vendor
tier fallback · live Neo4j perf timing.

## Tests

`uv run pytest -q` → all passing. Critical paths (chosen because they are the safety + correctness
spine): the **safety closure** (incl. bilateral + part-of + global-across-roles) and the **resolver
abstain** — both **mutation-proven** load-bearing. Plus retrieval-both-modes, the LangGraph degrade
edge, provenance persistence, redaction (allowlist/fail-closed), **CDS/SaMD guardrails + urgent
short-circuit**, **equipment eligibility + ladder-substitution (composes with safety)**, grounded
copilot, and the API re-asserting safety.

## Spec conformance

Every parent README + ASSESSMENT requirement maps to an automated check in
[`docs/ASSESSMENT_ORACLE.md`](./docs/ASSESSMENT_ORACLE.md) (pass / fail / skip / xfail per row).

```bash
uv run pytest tests/test_assessment_oracle.py -v   # oracle only
make oracle                                         # same, with summary line
pytest -k oracle -q                                 # filter full suite
```

Deferred items (free-form chat history/image UI, "what changed"/"compare weeks" prompts, goals/preferences
as graph nodes, mock login) use explicit **strict** `xfail` or `skip` — never a silent pass, and a deferred
row that starts passing FAILS the suite (forcing the matrix to be updated). Blood-panel + DEXA labs and the
copilot charts surface are now implemented (no longer deferred).
