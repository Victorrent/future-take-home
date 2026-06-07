/**
 * Knowledge-graph coaching platform · FROZEN TYPED SEAM (v2 — single workstream).
 *
 * The contract every builder binds to (HARNESS.md invariant #1), frozen in Step 1.
 * Expanded from the original A2 seam to the committed candidate spec's full surface:
 * two graphs (movement/clinical + member-context), ontology grounding (SKOS/PROV-O),
 * a 3-pass concept resolver, longitudinal signals, and the coach copilot.
 *
 * `RetrievedContextSlice` remains THE central seam: the graph/resolve/retrieve side
 * produces it, the generation AND copilot sides consume it. `GraphPath` provenance is
 * what makes every recommendation explainable AND auditable for injury-safety.
 *
 * Implemented by: feature_1 (GraphSchema, ontology), feature_2 (IngestInput), feature_3
 * (ConceptResolution), feature_4 (RetrievedContextSlice, GraphPath), feature_5
 * (Recommendation*, ExplanationTrace, SafetyFilterResult), feature_6 (Copilot*),
 * feature_7 (the API request/response wrappers).
 */

// ── 0 · Graph identity ────────────────────────────────────────────────────────
/** The platform holds TWO graphs that relate through shared Exercise/Joint concepts. */
export type GraphName = 'movement_clinical' | 'member_context';

// ── 1 · Movement / Clinical KG (feature_1) — A2-R1, A2-R15, A2-R18 ────────────
// Catalog taxonomy: 19 muscle groups, 9 joints, 36 movement patterns, 32 equipment types.
export type MovementNodeType =
  | 'Exercise'
  | 'MuscleGroup'
  | 'Joint'            // also models body regions; hierarchical via PART_OF
  | 'MovementPattern'  // e.g. "upper push – horizontal"
  | 'Equipment'
  | 'Injury'           // condition / contraindication source (SNOMED-grounded)
  | 'Condition';
export type MovementEdgeType =
  | 'TARGETS'          // Exercise   -> MuscleGroup
  | 'STRESSES'         // Exercise   -> Joint/region   (safety-relevant load)
  | 'LOADS_JOINT'      // Exercise   -> Joint          (kept for back-compat with STRESSES)
  | 'FOLLOWS_PATTERN'  // Exercise   -> MovementPattern
  | 'REQUIRES'         // Exercise   -> Equipment
  | 'PART_OF'          // Joint      -> Joint/region   (anatomy hierarchy: "knee" ⊃ sub-structures)
  | 'CONTRAINDICATES'  // Injury     -> Exercise       (the safety-critical edge)
  | 'BILATERAL_PAIR';  // Exercise   -> Exercise       (both sides; safety must traverse this)

// ── 2 · Member Context KG (feature_1/2) — A2-R15, A2-R20 ──────────────────────
export type MemberNodeType =
  | 'Member'
  | 'Goal'
  | 'Preference'
  | 'WorkoutSession'
  | 'AdherenceWeek'
  | 'BiomarkerReading'  // resting HR, HRV, sleep, weight trend
  | 'LabPanel'          // blood panel + DEXA
  | 'ChatMessage'
  | 'ChurnSignal'
  | 'AssignedPlan';     // coach-finalized plan assigned to a member (POST /assign)
export type MemberEdgeType =
  | 'HAS_INJURY'        // Member -> Injury           (cross-graph into movement/clinical)
  | 'HAS_GOAL'          // Member -> Goal
  | 'HAS_PREFERENCE'    // Member -> Preference
  | 'OWNS_EQUIPMENT'    // Member -> Equipment        (cross-graph)
  | 'COMPLETED'         // Member -> WorkoutSession
  | 'HAS_ADHERENCE'     // Member -> AdherenceWeek
  | 'HAS_BIOMARKER'     // Member -> BiomarkerReading
  | 'HAS_LAB'           // Member -> LabPanel
  | 'SENT'              // Member -> ChatMessage
  | 'FLAGGED_BY'        // Member -> ChurnSignal
  | 'HAS_ASSIGNED_PLAN' // Member -> AssignedPlan
  | 'INCLUDES_EXERCISE';// AssignedPlan -> Exercise   (cross-graph)

export type NodeType = MovementNodeType | MemberNodeType;
export type EdgeType = MovementEdgeType | MemberEdgeType;
export interface GraphNode { id: string; graph: GraphName; type: NodeType; props: Record<string, unknown>; }
export interface GraphEdge { from: string; to: string; type: EdgeType; props?: Record<string, unknown>; }

// ── 3 · Ontology grounding (feature_1) — A2-R16: SKOS mappings + PROV-O ────────
/** Source ontologies the catalog is grounded in; a small justified subset, used meaningfully. */
export type Ontology = 'OPE' | 'COPPER' | 'SNOMEDCT' | 'PROV-O' | 'SKOS';
/** SKOS mapping from a catalog/free-text term to a canonical ontology concept. */
export interface SkosMapping {
  localConceptId: string;                 // node id in our graph
  ontology: Ontology;
  externalId: string;                     // e.g. SNOMED CT code / OPE class IRI
  predicate: 'skos:exactMatch' | 'skos:closeMatch' | 'skos:broader' | 'skos:narrower' | 'skos:related';
  label?: string;
}
/** PROV-O provenance: why a recommendation/exclusion was made (W3C PROV-O subset). */
export interface ProvRecord {
  entity: string;                         // the recommendation/exclusion id
  wasGeneratedBy: string;                 // activity id (e.g. "safety-closure", "generation")
  used: string[];                         // graph node/edge ids the activity consumed
  wasDerivedFrom?: string[];              // upstream entities
  atTime?: string;                        // ISO timestamp, stamped post-run
}

// ── 4 · Concept resolution (feature_3) — A2-R17: 3-pass exact→fuzzy→embedding ──
export type ResolverPass = 'exact' | 'fuzzy' | 'embedding';
export type ResolutionStatus = 'resolved' | 'ambiguous' | 'unresolved';
/** Free text → canonical graph concept, with explicit confidence + graceful degradation. */
export interface ConceptResolution {
  rawTerm: string;                        // e.g. "bad lower back", "kettlebell", "knee"
  resolvedNodeId: string | null;          // canonical node id, or null when unresolved
  resolvedVia: ResolverPass | null;       // which pass succeeded
  confidence: number;                     // 0..1
  threshold: number;                      // the pass's accept threshold
  status: ResolutionStatus;               // ambiguous/unresolved ⇒ degrade gracefully (ask, don't guess)
  candidates?: { nodeId: string; score: number }[];  // for ambiguous, surfaced to the coach
}

// ── 5 · Retrieval (feature_4) — A2-R3 GraphRAG + A2-R5 provenance + A2-R20 ────
/** A path through the graph that justifies a downstream claim. */
export interface GraphPath { nodes: GraphNode[]; edges: GraphEdge[]; summary: string; }
export interface ScoredExercise { exerciseId: string; name: string; score: number; via: 'graph' | 'vector' | 'both'; }
/** Longitudinal signals the copilot/generation reason over (real series only — never fabricated). */
export interface LongitudinalSignals {
  adherenceWeekly: { weekOf: string; pct: number }[];
  adherenceTrend: 'improving' | 'flat' | 'declining';
  sleepHoursLast7?: number[];
  restingHrBpm?: number;
  hrvMs?: number;
  churnRisk?: ChurnRisk;
}
/** THE seam: resolve + traverse + vector retrieval assembled into the slice consumers read. */
export interface RetrievedContextSlice {
  memberId: string;
  resolved: ConceptResolution[];          // how the ask's terms mapped onto canonical concepts (A2-R17)
  injuries: GraphNode[];
  contraindicatedExerciseIds: string[];   // closure over CONTRAINDICATES ∪ BILATERAL_PAIR ∪ PART_OF(joint)
  candidateExercises: ScoredExercise[];   // post-safety-filter, ranked
  goals: GraphNode[];
  longitudinal?: LongitudinalSignals;     // adherence/biomarkers for personalization (A2-R20)
  provenance: GraphPath[];                // every path used to build this slice (A2-R5)
  prov?: ProvRecord[];                    // PROV-O records for the slice (A2-R16)
  retrieval: {
    graphHops: number;            // hops ATTEMPTED (pre-safety-filter) — high count ≠ grounded
    vectorMatches: number;        // vector hits clearing the match floor
    graphCandidateCount: number;  // POST-filter graph/both candidates — the grounding signal (A2-R3)
    topVectorScore: number;       // strongest vector cosine — admits STRONG vector-only slices
  };
}

// ── 6 · Generation + safety (feature_5) — A2-R4/R5/R11 ────────────────────────
export interface RecommendationRequest { memberId: string; ask: string; timeWindowMin?: number; availableEquipment?: string[]; }  // non-empty memberId/ask; timeWindowMin ∈ [5,120] (default 50) sizes the MAIN block; extra fields are REJECTED at the edge (extra="forbid", anti-IDOR). equipment labels REPLACE the owned set for this session; composes with safety — never reintroduces a contraindicated exercise.
export interface ExplanationClaim { text: string; supportedBy: GraphPath; }   // A2-R5: traceable to graph
export interface ExplanationTrace { claims: ExplanationClaim[]; }
export interface WorkoutBlock { phase: 'warmup' | 'main' | 'cooldown'; exercises: { exerciseId: string; name: string; sets?: number; reps?: string; rest?: string }[]; }
/** v1.2 · one of three deterministic prescription bands over the SAME safe pool. Safety is NOT a track axis: every track re-asserts the contraindication closure (0 contraindicated). */
export interface WorkoutTrack {
  id: 'deload' | 'standard' | 'progress';
  label: string;
  rpeTarget: string;                      // e.g. "RPE 5-6"
  recommended: boolean;                   // exactly one track is recommended=true
  recommendationReason?: string;          // set on the recommended track; cites the member's adherence/sleep/injury nodes
  workout: WorkoutBlock[];
  exercises: ScoredExercise[];
  explanation: ExplanationTrace;          // each track gets its OWN GraphPath-backed trace
  safety: SafetyFilterResult;             // re-asserted per track (0 contraindicated)
}
export interface RecommendationResponse {
  recommendation: string;
  workout?: WorkoutBlock[];               // structured plan for the generator surface — MIRRORS the recommended track
  exercises: ScoredExercise[];            // MIRRORS the recommended track
  explanation: ExplanationTrace;          // no claim without a GraphPath — MIRRORS the recommended track
  filteredOut?: { exerciseId: string; reason: string; path: GraphPath }[];  // provenance of exclusions
  safety: SafetyFilterResult;             // MIRRORS the recommended track
  tracks?: WorkoutTrack[];                // v1.2 · the three bands (de-load / standard / progress)
}
// A2-R26 · the coach's finalize action. POST /assign re-asserts the safety closure
// server-side, so a finalized selection can never carry a contraindicated exercise.
export interface AssignedPlanExercise { exerciseId: string; name: string; sets?: number; reps?: string; rest?: string; phase?: 'warmup' | 'main' | 'cooldown'; }
export interface AssignPlanRequest { memberId: string; exercises: AssignedPlanExercise[]; runId?: string; title?: string; notes?: string; }
export interface AssignedPlan { planId: string; memberId: string; assignedBy?: string; runId?: string; title: string; exercises: AssignedPlanExercise[]; droppedForSafety: string[]; assignedAt: string; notes?: string; productDisclaimer?: string; }
/** A2-R11: filtering holds even on thin context; recover rather than guess. */
export interface SafetyFilterResult {
  passed: boolean;
  removedExerciseIds: string[];           // filtered for contraindication (incl. bilateral pair / part-of)
  thinContext: boolean;                   // true ⇒ recommend conservatively / ask, do not fabricate
  relevanceMode: 'graph_grounded' | 'strong_vector' | 'thin';  // WHY admitted: graph-selected, limited-relevance vector-only, or degraded
}

// ── 7 · Coach copilot (feature_6) — A2-R19: retrieval over member context ─────
export type ChartKind = 'adherence_trend' | 'sleep_week' | 'message_pattern' | 'compare_last_4_weeks' | 'weight_trend';
export interface QuickPrompt { id: string; label: string; ask: string; }   // palette entries
export interface ChartSpec { kind: ChartKind; title: string; series: { x: string | number; y: number }[]; }
export interface MorningBrief {
  generatedFor: string;                   // ISO date
  tasks: { type: 'celebrate' | 'review_risk' | 'nudge' | string; text: string }[];
}
export interface ChurnRisk { level: 'low' | 'elevated' | 'high'; reasons: string[]; }
export interface ChatAttachment { type: 'image'; caption?: string; url?: string; }
export interface ChatMessage { ts: string; from: 'member' | 'coach'; text: string; attachments?: ChatAttachment[]; }
export interface CopilotQuery { memberId: string; ask: string; quickPromptId?: string; }
/** Grounded answer over the member-context graph — never invents data; cites what it used. */
export interface CopilotAnswer {
  answer: string;
  groundedIn: GraphPath[];                // member-context paths that back the answer (no fabrication)
  charts?: ChartSpec[];                   // rendered from real series only
  brief?: MorningBrief;                   // when the ask is "show me the brief"
  churn?: ChurnRisk;                      // when the ask is about risk
  thinContext: boolean;                   // true ⇒ say what's missing, do not guess
}

// ── 7b · Exercise mini-graph (v1.2) — read-only neighborhood for the UI ────────
/** The exercise node + a small slice of its USES_PATTERN/STRESSES/AFFECTS_REGION/REQUIRES
 *  neighborhood, each node tagged contraindicated for THIS member (the exercise via the
 *  member's closure; a neighbor pattern/joint when the member's closure contraindicates it). */
export interface ExerciseGraph {
  exerciseId: string;
  name: string;
  nodes: { id: string; label: string; type: NodeType; contraindicated: boolean }[];
  edges: { from: string; to: string; type: EdgeType }[];
}

// ── 8 · API wrappers (feature_7) — A2-R6: typed request/response ──────────────
export interface ApiError { code: string; message: string; }
export type ApiResult<T> = { ok: true; data: T } | { ok: false; error: ApiError };
