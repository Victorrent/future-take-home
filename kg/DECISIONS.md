# DECISIONS — tradeoffs, what was cut, and why

Architecture decisions as a lightweight ADR. The governing principle: **safety is a deterministic
graph traversal, not a prompt** — every other choice serves that, or is cut to protect the time budget.

## Decisions

1. **Single Neo4j property graph, two logical subgraphs (by label), not a triple store / federation.**
   The hardest requirement is deterministic traversal for safety + provenance, which maps to Neo4j's
   node-relationship-path model. Federation is unwarranted until multiple independently-governed graphs
   exist. *Reversal trigger:* clinical interoperability becomes the priority → revisit RDF/SNOMED-native.

2. **In-memory graph for the runtime/tests; Neo4j as a swappable adapter.** The whole pipeline is
   provable in pure Python (hermetic, fast TDD, dominant-oracle-first) with no live DB; `graph_store_neo4j.py`
   implements the same `ReadGraph`/`WriteGraph` protocols for `docker compose up`. *Tradeoff:* two impls.

3. **Single-vendor Claude; local TF-IDF embeddings; no cross-cloud failover.** Collapses the compliance
   surface to one vendor, keeps evals stable (no silent model drift), zero embedding egress. On inference
   failure we **degrade in place** (graph-filtered partial), never fail over to a second cloud — that's a
   documented v3 track, not v1. *De-risk:* a weak local embedding → the resolver **abstains**, it does not
   mis-resolve, so the quality ceiling is safe, not dangerous.

4. **LangGraph as the deterministic StateGraph runtime (required); multi-agent orchestration is not.**
   Gate-worthy determinism comes from explicit nodes + conditional (thin-context→degrade) + retry
   (gate-fail→re-enter) edges — control flow we own. Multiple sub-agents / an **LLM** orchestration router
   would be polish, not safety, so they're cut — the copilot's free-text router (#13) is a deterministic
   keyword map, not an agent.

5. **Langfuse (self-host) over LangSmith; redaction is allowlist + fail-closed + wired.** Open-core,
   stack-agnostic, data-sovereign. The redaction span is **default-deny** (only `runId`, node, latency,
   model id, contraindicated_count, gate outcomes cross the boundary) — a cross-model audit (Gemini)
   caught an earlier blocklist version that failed open; it was rebuilt allowlist-first.

6. **PoLP: read-only retrieval vs. write-only persistence; server-bound principals + caseload anti-IDOR.**
   Assume-breach control plane. `practitionerId`/`roleId` are bound server-side, never from the client; the
   body `memberId` is **authorized against the caller's caseload** (`Practitioner -FOR_MEMBER-> Member`) on
   every PHI surface (`/recommend` · `/copilot` · `/series` · `/members`) — off-caseload returns a generic
   403 with zero PHI. A cross-model threat review (codex) found this check missing on `/recommend`; it was
   reproduced red and fixed to green, symmetric with `/copilot`. The read handle is hardened so a read-only
   holder cannot reach the backing graph. *Cut to v2:* per-role `RoleScope` data-scoping (the asymmetry —
   role-scoped *context* but **global** safety closure — is designed in but not yet enforced per-role).

7. **Equipment substitution: deterministic graph-derivation backbone, not curated rules (and not ML).**
   Eligibility is `required ⊆ available`; substitution finds a same-`USES_PATTERN`, equipment-eligible,
   non-contraindicated alternative, ranked to **scale the load ladder down only as far as necessary**
   (barbell → DB/KB → bodyweight). Chosen over hand-curated per-pattern ladders because it generalizes
   to all 36 patterns with zero curation and stays graph-traceable; chosen over ML because a learned
   substitute is a black box that fights the auditability thesis. The thin curated `REGRESSES_TO` edge
   layer is added **only where the data heuristic is demonstrably coaching-wrong** (Rule of Three), not
   speculatively. `available` is a **parameter**, not a hardcoded gym-tool list — exposed per-request as an
   optional `availableEquipment` override (the coach unchecks gear for a session → the plan re-substitutes
   live, composing with the safety closure, never reintroducing a contraindicated exercise), and the
   forward-compat seam for the travel layer below.

8. **Wellness/coaching product boundary (not CDS/SaMD).** Future KG coaching is coach-facing exercise
   programming and operational member context — not clinical decision support or a medical device.
   Graph `Condition` nodes are **movement constraints** for programming, not stored diagnoses; clinical
   ontologies (SNOMED/OPE/COPPER) align terminology only. **Biomarker/lab handling:** seed data in
   the member profiles include resting HR, HRV, sleep, blood panel, and DEXA; ingest now materializes
   **adherence, sleep, workout sessions, churn signals, and lab/biomarker results** (incl. blood panel +
   DEXA) as member-context nodes via `HAS_ADHERENCE_POINT`/`HAS_SLEEP_SUMMARY`/`HAS_LAB_RESULT`/`HAS_BIOMARKER`;
   the copilot surfaces labs **descriptively and coach-framed** (`_answer_labs` — QoQ, values, calm bands)
   but they stay **outside the safety/eligibility spine** — never gating exercise selection. Any lab/biomarker
   surface must be **descriptive + coach-framed**
   (QoQ, values, calm bands) — never standalone clinical interpretation. **Medication/GLP-1 handling**
   follows the same boundary: a `Medication` node (`TAKES_MEDICATION`, e.g. semaglutide) is **coach-framed
   context only** — an active GLP-1 grounds a training note (lean-mass / protein priority), never a
   medication directive; the language policy bans start/stop/adjust-medication phrasing. Runtime guardrails
   (`kg.guardrails`, `docs/LANGUAGE_POLICY.yaml`) enforce banned CDS language; urgent symptoms
   short-circuit to an emergency disclaimer with no workout. API/UI carry `productDisclaimer`.
   *Reversal trigger:* regulated clinical decision support becomes in-scope → full SaMD quality system,
   not just language gates.

9. **`freetext_extractor.py` salvaged, not wired.** Rule-based freeText → structured-facts extraction
   from the legacy `2-knowledge-graph` scaffold lives at `src/kg/freetext_extractor.py` (additive-only
   injuries/goals/equipment; safety-flip denial list). v1 ingest uses typed member JSON, so the module
   is documented but not on the runtime path until chat-snippet ingest is in scope.

10. **HIPAA deployment architecture (Bedrock · self-host Langfuse · KMS) — see `docs/ADR_HIPAA_DEPLOYMENT.md`.**
    Posture is HIPAA-ready-now / PHI-later: Claude via **Amazon Bedrock** (ZDR satisfied by the AWS BAA, not
    a separate Anthropic agreement; cost = no server-side tools), self-host Langfuse in-VPC, KMS at rest +
    TLS in transit, edge authn (Cognito) feeding the existing server-bound principal (#6), PHI-access audit
    trail. **No medical-specific LLM** — safety is the graph closure, not the model. *Reversal trigger:*
    need server-side tools / same-day parity → first-party Anthropic API + BAA + ZDR.

11. **Opaque identifiers — no PII in any id.** Member and coach ids are opaque ULIDs (Crockford base32,
    which structurally cannot spell a name); the name lives **only in node props**, never an identifier.
    This keeps the "an id is safe to log/correlate" assumption *true* — derived node ids
    (adherence/sleep/session/churn) and exception args carry no name. A regression test asserts no graph
    node id contains a member-or-coach name substring.

12. **Multi-member caseload, one session coach.** Ingest loads every `data/members/*.json`; the
    server-bound demo coach **serves the whole caseload** (`-FOR_MEMBER->` each member), so the dashboard
    switcher works while anti-IDOR holds (a member off the caseload still 403s). `GET /members` is
    caseload-scoped, never the whole graph. The four seed members exercise distinct closures (knee/ankle/
    shoulder) and equipment regimes (barbell-haves vs. -nots), so the safety + substitution differences are
    graph-true, not staged.

13. **Copilot built (v1.1), grounded over the member-context graph.** Three quick prompts
    (morning_brief/adherence_trend/sleep_recovery) + a **deterministic server-side intent router** route
    free-text to grounded handlers (incl. exclusions/injury); every data claim carries a non-empty
    `GraphPath`, and missing data yields honest `thinContext` — no fabrication, no LLM in the routing.
    Charts render from a real `GET /series` (adherence/sleep/engagement walked off nodes).

14. **Frozen seam — single source in the deliverable.** `schemas/a2-wireframe.ts` is the canonical seam
    (mirrored by `models.py`; carries `availableEquipment`). The former harness mirror has been moved out
    of the submission, so the in-repo copy is now the only source.

## What was cut, and why (the ledger)

| Cut | Why | Cost of the cut |
|---|---|---|
| Open-ended LLM copilot chat + image attachments | A grounded, deterministic copilot ships instead (no fabrication) | Coach gets graph-backed answers, not free-form chat or vision |
| Full biomarker/lab **reasoning** that gates eligibility | Out of the safety spine; labs/biomarkers are ingested + surfaced descriptively but never gate exercise selection | Blood panel + DEXA materialized (`HAS_LAB_RESULT`/`HAS_BIOMARKER`), coach-framed via `_answer_labs`; guardrails enforce descriptive-only |
| FHIR coach/role/cert layer (v3) | Beyond the single-member spec; additive standout | Coach-matching/escalation not built |
| Same-vendor tier fallback, eval-regression CI, full role-scope | v2 hardening, not v1 ship | Documented production-realism, not on the demo path |

## Planned extension — travel/hotel environmental objects

Equipment is currently a flat formal-equipment set. The next layer models **environmental objects**
(chairs, towels, beds, desks, luggage, walls) as **capability-bearing nodes with safety state**, so a
member with "no equipment" still has substitution capacity in a hotel room. It drops onto the
`available`-set seam without changing eligibility/substitution:

```
distinguish formal_equipment vs environmental_object
AVAILABLE_IN_CONTEXT(hotel_room, chair)         # context layer
AFFORDS(chair, elevation) ; AFFORDS(towel, slider)
ENABLES(elevation, incline_pushup)              # object -> affordance -> exercise family
UNSAFE_IF(chair_jump, has_wheels=true)          # object-state safety predicates:
   is_stable · has_wheels · supports_bodyweight · surface_is_slippery · noise_tolerant · space_class
PREFERRED_TRAVEL_SUB(horizontal_pull, luggage_row)   # thin curated REGRESSES_TO / TRAVEL_SUBSTITUTES_TO
```

A `context=travel` re-ranking would prefer floor/wall over loaded-furniture in unknown rooms, penalize
dynamic-impact when `noise_tolerant=false`, and penalize object-dependent moves when stability is
unknown — so the graph rejects coaching-wrong-but-mechanically-plausible subs (e.g. chair jumps in a
small upstairs room). Start with a ~10–15 object affordance ontology before any branded-program logic.
