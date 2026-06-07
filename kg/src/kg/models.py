"""Pydantic v2 mirror of the FROZEN TYPED SEAM — v1-core subset.

Source of truth: ../schemas/a2-wireframe.ts (in-repo; relative to the kg/ project root)
The TS seam is authoritative; this module MIRRORS it (HARNESS invariant #1).
Only the v1-core slice is mirrored here (BUILD_PLAN.md "Time-boxed delivery").
Names are kept faithful to the TS interfaces/fields.

These models are Pydantic-validated on the graph WRITE path
(gate: assert_graph_models_pydantic_validated).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def _require_grounded(path: GraphPath) -> GraphPath:
    """A GROUNDING path must trace to a real edge: >=1 node AND >=1 edge (A2-R5).

    Enforced only where a path BACKS a claim (ExplanationClaim.supportedBy,
    CopilotAnswer.groundedIn) — NOT on GraphPath itself, since degraded/
    placeholder provenance (FilteredOutEntry.path, the degrade fallbacks) builds
    edgeless paths by design.
    """
    if not path.nodes or not path.edges:
        raise ValueError("grounding GraphPath must have >=1 node and >=1 edge")
    return path

# ── 0 · Graph identity ────────────────────────────────────────────────────────
# ONE store, two LOGICAL subgraphs separated by a label (not separate DBs).
GraphName = Literal["movement_clinical", "member_context"]

# ── 1 · Movement / Clinical KG node + edge types ─────────────────────────────
MovementNodeType = Literal[
    "Exercise",
    "MuscleGroup",
    "Joint",
    "BodyRegion",
    "MovementPattern",
    "Equipment",
    "Condition",
    "Symptom",
    "ContraindicationRule",
    "OntologyConcept",
    "CatalogTerm",
]
MovementEdgeType = Literal[
    "TARGETS",
    "STRESSES",
    "AFFECTS_REGION",
    "USES_PATTERN",
    "REQUIRES",
    "PART_OF",
    "CONTRAINDICATES",
    "SENSITIZES",
    "BILATERAL_PAIR",
    "ALIGNED_TO",
    "SKOS_EXACT_MATCH",
    "SKOS_CLOSE_MATCH",
]

# ── 2 · Member Context KG node + edge types ──────────────────────────────────
# v1-core mirrors the baseline member types; Phase-2 coach/role/cert layer is
# documented in the TS seam but NOT mirrored here (deferred to v3).
MemberNodeType = Literal[
    "Member",
    "Practitioner",
    "Goal",
    "Preference",
    "Biomarker",
    "LabResult",
    "SleepSummary",
    "WorkoutSession",
    "AdherencePoint",
    "ChatMessage",
    "ImageAsset",
    "ChurnSignal",
    "Medication",
    "AssignedPlan",
]
MemberEdgeType = Literal[
    "HAS_GOAL",
    "HAS_PREFERENCE",
    "HAS_CONDITION",
    "HAS_SYMPTOM",
    "OWNS_EQUIPMENT",
    "HAS_BIOMARKER",
    "HAS_LAB_RESULT",
    "HAS_SLEEP_SUMMARY",
    "COMPLETED",
    "HAS_ADHERENCE_POINT",
    "EXCHANGED_MESSAGE",
    "HAS_IMAGE",
    "HAS_CHURN_SIGNAL",
    "TAKES_MEDICATION",
    "HAS_ASSIGNED_PLAN",
    "INCLUDES_EXERCISE",
]

# ── 3 · Provenance / decisioning subgraph node + edge types ───────────────────
ProvenanceNodeType = Literal[
    "PromptRequest", "ResolverMatch", "DecisionRun", "ProvenanceDecision"
]
ProvenanceEdgeType = Literal[
    "FOR_MEMBER",
    "RESOLVED_TO",
    "MATCHES",
    "BASED_ON",
    "SELECTED",
    "FILTERED_OUT",
    "USED_RULE",
    "ABOUT_EXERCISE",
    "IN_RUN",
    "SUPPORTED_BY",
]

# Union node/edge type aliases (mirror NodeType / EdgeType in the seam).
NodeType = (
    MovementNodeType | MemberNodeType | ProvenanceNodeType
)
EdgeType = MovementEdgeType | MemberEdgeType | ProvenanceEdgeType


# ── Graph identity carriers — Pydantic-validated on the write path ────────────
class GraphNode(BaseModel):
    """A node in one of the two logical subgraphs.

    `graph` carries the subgraph label (movement_clinical | member_context);
    `type` carries the node type.
    """

    id: str
    graph: GraphName
    type: NodeType
    props: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    """A typed, directed edge. `type` carries the edge type."""

    from_: str = Field(alias="from")
    to: str
    type: EdgeType
    props: dict[str, Any] | None = None

    model_config = {"populate_by_name": True}


# ── 4 · GraphPath (provenance evidence) ──────────────────────────────────────
class GraphPath(BaseModel):
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    summary: str = ""


# ── 5 · Concept resolution (3-pass exact→fuzzy→embedding) ────────────────────
ResolverPass = Literal["exact", "fuzzy", "embedding"]
ResolutionStatus = Literal["resolved", "ambiguous", "unresolved"]


class ResolutionCandidate(BaseModel):
    """An entry in ConceptResolution.candidates."""

    nodeId: str
    score: float


class ConceptResolution(BaseModel):
    rawTerm: str
    resolvedNodeId: str | None = None
    resolvedVia: ResolverPass | None = None
    confidence: float
    threshold: float
    status: ResolutionStatus
    candidates: list[ResolutionCandidate] | None = None


# ── 6 · Retrieval seam ───────────────────────────────────────────────────────
class ScoredExercise(BaseModel):
    exerciseId: str
    name: str
    score: float
    via: Literal["graph", "vector", "both"]


class RetrievalStats(BaseModel):
    """RetrievedContextSlice.retrieval — proves both modes contributed.

    `graphHops` counts traversal hops ATTEMPTED (pre-safety-filter); a high count
    with zero surviving graph candidates means every graph-reachable exercise was
    contraindicated. `graphCandidateCount` is the POST-filter count of exercises
    the graph actually surfaced — the load-bearing grounding signal. `topVectorScore`
    is the best vector cosine, used to admit STRONG vector-only slices.
    """

    graphHops: int
    vectorMatches: int
    graphCandidateCount: int = 0
    topVectorScore: float = 0.0


class RetrievedContextSlice(BaseModel):
    """THE central seam. resolve + traverse + vector retrieval are assembled
    into the slice that generation (and, later, copilot) read.

    `contraindicatedExerciseIds` is the GLOBAL union of ALL practitioners'
    contraindications for this member — role-scoping limits what is SHOWN,
    never what CONSTRAINS safety. The closure is:
        Condition -CONTRAINDICATES-> MovementPattern / -SENSITIZES-> Joint
        traversed back through USES_PATTERN / STRESSES / AFFECTS_REGION,
        unioned with BILATERAL_PAIR and PART_OF.
    """

    memberId: str
    # Least-privilege scoping: practitionerId/roleId are bound server-side from
    # the session — NEVER from the client/LLM (anti-IDOR). Present from day one
    # so the slice is role-aware by construction (v1 instantiates the coach role).
    practitionerId: str
    roleId: str
    resolved: list[ConceptResolution] = Field(default_factory=list)
    conditions: list[GraphNode] = Field(default_factory=list)
    # GLOBAL union — see class docstring.
    contraindicatedExerciseIds: list[str] = Field(default_factory=list)
    candidateExercises: list[ScoredExercise] = Field(default_factory=list)
    provenance: list[GraphPath] = Field(default_factory=list)
    retrieval: RetrievalStats


# ── 7 · Generation + safety ──────────────────────────────────────────────────
# Duration window bounds (minutes) — a request outside this is rejected at the
# edge. DEFAULT_TIME_WINDOW_MIN is the implicit window when the client omits one.
MIN_TIME_WINDOW_MIN = 5
MAX_TIME_WINDOW_MIN = 120
DEFAULT_TIME_WINDOW_MIN = 50


class RecommendationRequest(BaseModel):
    # extra="forbid": reject unknown body fields at the edge (no silent acceptance
    # of a misspelled / injected field — anti-IDOR depth: practitionerId/roleId can
    # never sneak in via the body).
    model_config = {"extra": "forbid"}

    memberId: str = Field(min_length=1)
    ask: str = Field(min_length=1)
    timeWindowMin: int | None = Field(
        default=None, ge=MIN_TIME_WINDOW_MIN, le=MAX_TIME_WINDOW_MIN
    )
    # Optional equipment override (labels, e.g. ["Dumbbell", "Kettlebell"]). When
    # present, REPLACES the member's owned-equipment set for this session's
    # eligibility + substitution. Composes with safety — never reintroduces a
    # contraindicated exercise. Mirrors a2-wireframe.ts RecommendationRequest.
    availableEquipment: list[str] | None = None


class WorkoutExercise(BaseModel):
    """An exercise entry inside a WorkoutBlock."""

    exerciseId: str
    name: str
    sets: int | None = None
    reps: str | None = None
    rest: str | None = None


class WorkoutBlock(BaseModel):
    phase: Literal["warmup", "main", "cooldown"]
    exercises: list[WorkoutExercise] = Field(default_factory=list)


RelevanceMode = Literal["graph_grounded", "strong_vector", "thin"]


class SafetyFilterResult(BaseModel):
    passed: bool
    removedExerciseIds: list[str] = Field(default_factory=list)
    # true ⇒ recommend conservatively / ask, do not fabricate.
    thinContext: bool = False
    # WHY the slice was admitted: a surviving graph/both candidate
    # (graph_grounded), a strong vector-only top score (strong_vector), or neither
    # (thin → degrade). Distinguishes graph-selected from limited-relevance picks.
    relevanceMode: RelevanceMode = "thin"


class FilteredOutEntry(BaseModel):
    """RecommendationResponse.filteredOut — provenance of an exclusion."""

    exerciseId: str
    reason: str
    path: GraphPath


# ── A2-R5 · GraphPath-backed explanation (no claim without a path) ────────────
class ExplanationClaim(BaseModel):
    """One explanation claim traceable to graph relationships, not prose.

    `supportedBy` is the GraphPath that BACKS this claim — every claim a
    recommendation makes traces to actual graph edges (USES_PATTERN / STRESSES /
    CONTRAINDICATES / ...), so the explanation is auditable for injury-safety.
    """

    text: str
    supportedBy: GraphPath

    _grounded = field_validator("supportedBy")(_require_grounded)


class ExplanationTrace(BaseModel):
    """The structured, graph-backed explanation for a recommendation.

    Mirrors the TS seam `ExplanationTrace { claims: ExplanationClaim[] }`. No
    claim may be made without a GraphPath backing it (A2-R5).
    """

    claims: list[ExplanationClaim] = Field(default_factory=list)


TrackId = Literal["deload", "standard", "progress"]


class WorkoutTrack(BaseModel):
    """One of three DETERMINISTIC prescription bands over the SAME safe pool (v1.2).

    Safety is NOT a track axis: every track draws from the one safety-filtered
    candidate set and re-asserts the contraindication closure (`safety` carries
    the SAME removed set; 0 contraindicated in `workout`/`exercises`). Tracks
    differ only by prescription band (sets x reps x rest + an RPE target) and a
    priority_tier selection tilt within the safe set. Exactly ONE track is
    `recommended=true`, set by the deterministic graph-default rule with a
    `recommendationReason` citing the member's adherence/sleep/injury nodes.
    """

    id: TrackId
    label: str
    rpeTarget: str
    recommended: bool = False
    recommendationReason: str | None = None
    workout: list[WorkoutBlock] = Field(default_factory=list)
    exercises: list[ScoredExercise] = Field(default_factory=list)
    explanation: ExplanationTrace = Field(default_factory=ExplanationTrace)
    safety: SafetyFilterResult


class RecommendationResponse(BaseModel):
    recommendation: str
    # workout/exercises/explanation/safety MIRROR the recommended track (back-compat).
    workout: list[WorkoutBlock] = Field(default_factory=list)
    exercises: list[ScoredExercise] = Field(default_factory=list)
    # A2-R5: structured, graph-backed trace — NOT free-form prose.
    explanation: ExplanationTrace = Field(default_factory=ExplanationTrace)
    filteredOut: list[FilteredOutEntry] = Field(default_factory=list)
    runId: str | None = None
    safety: SafetyFilterResult
    # v1.2 · the three deterministic bands (de-load / standard / progress).
    tracks: list[WorkoutTrack] = Field(default_factory=list)
    # Non-regulatory coaching boundary (CDS/SaMD guardrails · Phase 1).
    productDisclaimer: str | None = None


# ── 7b · Exercise mini-graph (v1.2) — read-only neighborhood for the UI ───────
class ExerciseGraphNode(BaseModel):
    id: str
    label: str
    type: NodeType
    contraindicated: bool


class ExerciseGraphEdge(BaseModel):
    from_: str = Field(alias="from")
    to: str
    type: EdgeType

    model_config = {"populate_by_name": True}


class ExerciseGraph(BaseModel):
    """The exercise node + a capped slice of its movement/anatomy/equipment
    neighborhood, each node tagged contraindicated for ONE member."""

    exerciseId: str
    name: str
    nodes: list[ExerciseGraphNode] = Field(default_factory=list)
    edges: list[ExerciseGraphEdge] = Field(default_factory=list)


# ── 7c · Exercise alternatives (v1.2) — manual swap candidates for ONE member ──
class ExerciseAlternative(BaseModel):
    """One graph-grounded swap candidate: same movement pattern, equipment-eligible
    for the member, injury-safe. `path` proves it — original -USES_PATTERN-> shared,
    candidate -USES_PATTERN-> shared (2 edges) — so graphCitation renders the trace."""

    exerciseId: str
    name: str
    sharedPattern: str
    muscleGroups: list[str] = Field(default_factory=list)
    path: GraphPath


class ExerciseAlternatives(BaseModel):
    """The full ranked alternative set for ONE exercise viewed for ONE member.
    The server returns ALL valid alternatives; the 'not already in this plan'
    filter is client state (the plan is a mutable client-side selection)."""

    exerciseId: str
    name: str
    alternatives: list[ExerciseAlternative] = Field(default_factory=list)


# ── 8 · Provenance write-path (explicit DecisionRun subgraph) ─────────────────
class AssignedPlanExercise(BaseModel):
    """One exercise in a coach-finalized AssignedPlan."""

    model_config = {"extra": "forbid"}

    exerciseId: str
    name: str
    sets: int | None = None
    reps: str | None = None
    rest: str | None = None
    phase: Literal["warmup", "main", "cooldown"] | None = None


class AssignPlanRequest(BaseModel):
    """A coach finalizing a generated plan for a member (POST /assign).

    The server RE-ASSERTS the safety closure: any submitted exercise that is
    contraindicated for the member is dropped before persistence — a coach (or a
    tampered client) can never assign past the deterministic safety spine.
    """

    model_config = {"extra": "forbid"}

    memberId: str
    exercises: list[AssignedPlanExercise] = Field(default_factory=list)
    runId: str | None = None  # the DecisionRun this plan was generated from
    title: str | None = None
    notes: str | None = None


class AssignedPlan(BaseModel):
    """A persisted, coach-finalized plan assigned to a member."""

    planId: str
    memberId: str
    assignedBy: str | None = None  # server-bound practitionerId
    runId: str | None = None
    title: str
    exercises: list[AssignedPlanExercise] = Field(default_factory=list)
    droppedForSafety: list[str] = Field(default_factory=list)  # exerciseIds the closure removed
    assignedAt: str  # ISO-8601
    notes: str | None = None
    productDisclaimer: str | None = None


class DecisionRun(BaseModel):
    """Persisted at generation time; one run per RecommendationRequest.

    `actorId` is AUDIT METADATA ONLY — the agent/service principal id; never
    a credential. `practitionerId`/`roleId` un-blur which human/role the run
    acted for (bound server-side, anti-IDOR).
    """

    runId: str
    memberId: str
    promptText: str
    createdAt: str | None = None
    selectedExerciseIds: list[str] = Field(default_factory=list)
    filteredOutExerciseIds: list[str] = Field(default_factory=list)
    usedRuleIds: list[str] = Field(default_factory=list)
    actorId: str
    actorType: Literal["agent", "service", "practitioner"]
    practitionerId: str | None = None
    roleId: str | None = None


class ProvenanceDecision(BaseModel):
    decisionId: str
    action: Literal["selected", "filtered_out"]
    rankScore: float | None = None
    reasonText: str
    traceType: Literal["graph_traversal"] = "graph_traversal"
    aboutExerciseId: str
    # OntologyConcept | Condition | Joint | Equipment | Preference ids.
    supportedByNodeIds: list[str] = Field(default_factory=list)
    roleId: str | None = None


# ── 9 · Coach copilot (feature_6 · A2-R19) ───────────────────────────────────
# Mirrors a2-wireframe.ts §9 (CopilotAnswer / LongitudinalSignals / MorningBrief).
# v1-core slice: seam `charts` + ChatMessage/ChartSpec are OMITTED (no charts in
# the UI); LongitudinalSignals HR/HRV stay optional, unset unless trivially carried.
AdherenceTrend = Literal["improving", "flat", "declining"]


class ChurnRisk(BaseModel):
    level: Literal["low", "elevated", "high"]
    reasons: list[str] = Field(default_factory=list)


class LongitudinalSignals(BaseModel):
    """Real series only — never fabricated (seam lines 148-156)."""

    adherenceWeekly: list[dict[str, Any]] = Field(default_factory=list)  # {weekOf, pct}
    adherenceTrend: AdherenceTrend
    sleepHoursLast7: list[float] | None = None
    restingHrBpm: int | None = None
    hrvMs: int | None = None
    churnRisk: ChurnRisk | None = None


class QuickPrompt(BaseModel):
    id: str
    label: str
    ask: str


class MorningBriefTask(BaseModel):
    type: str  # 'celebrate' | 'review_risk' | 'nudge' | str (seam keeps it open)
    text: str


class MorningBrief(BaseModel):
    generatedFor: str  # ISO date
    tasks: list[MorningBriefTask] = Field(default_factory=list)


class CopilotQuery(BaseModel):
    memberId: str
    ask: str = ""
    quickPromptId: str | None = None


class CopilotAnswer(BaseModel):
    answer: str
    groundedIn: list[GraphPath] = Field(default_factory=list)
    brief: MorningBrief | None = None
    churn: ChurnRisk | None = None
    thinContext: bool = False
    productDisclaimer: str | None = None

    @field_validator("groundedIn")
    @classmethod
    def _grounded_entries(cls, paths: list[GraphPath]) -> list[GraphPath]:
        # Every emitted grounding path must trace to a real edge (>=1 node AND
        # >=1 edge). An empty list (thin/refused answer) is fine — nothing claimed.
        for p in paths:
            _require_grounded(p)
        return paths
