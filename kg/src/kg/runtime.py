"""Minimal LangGraph StateGraph — resolve -> retrieve -> generate -> persist.

A2-R26 / gate_deterministic_workflow_engine. ONE graph, explicit typed state,
explicit edges, NO sub-agents / no router. The model (when used) is a stateless
step inside a deterministic DAG we own (12-factor: own your control flow).

Topology:

    resolve ──> retrieve ──[conditional]──> generate ──[conditional]──> persist ─> END
                              │ thin/empty                 │ references a
                              ▼                            ▼ contraindicated id
                           degrade ───────────────────> persist        │
                              ▲                                         │
                              └──────────── retry_generate ─────────────┘
                                        (max 1 retry, then degrade)

Conditional edges:
  * after retrieve — empty/thin candidate set -> `degrade` (deterministic
    partial: "synthesis unavailable — manual review", with the graph-filtered
    set; NEVER fabricate).
  * after generate — if the produced workout references ANY contraindicated id,
    -> `retry_generate` (once), then `degrade`. This is defense-in-depth: the
    safety closure already filtered candidates, so a violation should be
    impossible — but the pipeline refuses to ship one regardless.

`persist` writes ONE DecisionRun + ONE ProvenanceDecision via the WriteGraph
handle (PoLP — only persist holds a writer). Resolve/retrieve/generate see only
the ReadGraph.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from time import perf_counter
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from kg.generate import DeterministicStubGenerator, Generator, GuardrailViolation
from kg.graph_store import GraphStore
from kg.guardrails import (
    EMERGENCY_DISCLAIMER,
    PRODUCT_DISCLAIMER,
    is_urgent_symptom,
    scan_response_texts,
)
from kg.ingest import equipment_id
from kg.models import (
    DEFAULT_TIME_WINDOW_MIN,
    ConceptResolution,
    DecisionRun,
    ExplanationClaim,
    ExplanationTrace,
    FilteredOutEntry,
    GraphPath,
    ProvenanceDecision,
    RecommendationRequest,
    RecommendationResponse,
    RetrievedContextSlice,
    SafetyFilterResult,
    TrackId,
    WorkoutBlock,
    WorkoutTrack,
)
from kg.observability import CapturingTracer, Tracer, build_span
from kg.resolve import ConceptResolver
from kg.retrieve import GraphRagRetriever
from kg.tracks import (
    BANDS,
    TRACK_ORDER,
    DurationBand,
    band_blocks,
    default_track,
    duration_band,
    select_for_band,
)

MAX_RETRIES = 1
# A slice with fewer candidates than this is "thin" -> degrade to manual review.
THIN_CANDIDATE_FLOOR = 1
# Vector-only floor: a slice with NO surviving graph/both candidate is admitted as
# a (limited-relevance) plan ONLY if its top vector cosine clears this. Below it,
# weak char-gram noise — degrade to manual review rather than ship a guess.
VECTOR_ONLY_STRONG_FLOOR = 0.30


class PipelineState(TypedDict, total=False):
    """The typed StateGraph state (we own it; serialize/resume off it)."""

    memberId: str
    practitionerId: str
    roleId: str
    ask: str
    timeWindowMin: int | None
    # Equipment override (node ids) for this session; None ⇒ use the owned set.
    availableEquipment: set[str] | None
    resolved: list[ConceptResolution]
    slice: RetrievedContextSlice
    relevanceMode: str
    response: RecommendationResponse
    runId: str
    error: str | None
    retry_count: int
    urgent_short_circuit: bool
    guardrail_passed: bool


def _extract_terms(ask: str) -> list[str]:
    """Naive deterministic term extraction from the ask.

    v1-core keeps this dumb on purpose: split on stopwords/punctuation and keep
    multi-word phrases the resolver can match. The resolver's ABSTAIN handles
    junk terms safely, so over-extraction is harmless.
    """
    stop = {
        "a", "an", "the", "my", "i", "have", "with", "for", "to", "and", "of",
        "is", "in", "on", "want", "need", "please", "build", "me", "give",
        "session", "workout", "do", "some", "that", "avoid", "around", "no",
    }
    cleaned = "".join(c.lower() if (c.isalnum() or c.isspace()) else " " for c in ask)
    words = [w for w in cleaned.split() if w and w not in stop]
    # Keep unigrams + adjacent bigrams (e.g. "left knee").
    terms: list[str] = list(dict.fromkeys(words))
    for i in range(len(words) - 1):
        terms.append(f"{words[i]} {words[i + 1]}")
    return terms


def _relevance_mode(slice_: RetrievedContextSlice) -> str:
    """Hybrid threshold grounding policy → graph_grounded | strong_vector | thin.

    `graphHops` counts traversal hops ATTEMPTED before the safety filter, so a high
    count can co-exist with ZERO surviving graph candidates (every graph-reachable
    exercise was contraindicated). The load-bearing signal is the POST-filter
    `graphCandidateCount`, not `graphHops`:

      * >= 1 surviving graph/both candidate -> graph_grounded.
      * else, vector-only top score >= floor -> strong_vector (LIMITED relevance,
        labelled as such — not graph-selected).
      * else -> thin (degrade to manual review).

    Closes the verified gap where weak vector-only slices (top ~0.18) shipped as
    non-thin because `graphHops > 0` falsely implied grounding.
    """
    if len(slice_.candidateExercises) < THIN_CANDIDATE_FLOOR:
        return "thin"
    stats = slice_.retrieval
    if stats.graphCandidateCount >= 1:
        return "graph_grounded"
    if stats.topVectorScore >= VECTOR_ONLY_STRONG_FLOOR:
        return "strong_vector"
    return "thin"


class RecommendationPipeline:
    """Builds + runs the LangGraph pipeline over any GraphStore (in-memory or Neo4j)."""

    def __init__(
        self,
        store: GraphStore,
        generator: Generator | None = None,
        actor_id: str = "agent:kg-coach",
        tracer: Tracer | None = None,
    ) -> None:
        self._store = store
        self._read = store.read()  # PoLP: resolve/retrieve/generate get read only
        self._generator = generator or DeterministicStubGenerator()
        self._actor_id = actor_id
        self._tracer = tracer or CapturingTracer()
        # Share ONE embedder across resolver + retriever (BUILD_PLAN: reuse one
        # model for the 3rd resolver pass and the vector rank).
        self._retriever = GraphRagRetriever(self._read)
        self._resolver = ConceptResolver(self._read, embedder=self._retriever._embedder)
        self._graph = self._build_graph()

    # ── graph wiring ────────────────────────────────────────────────────────────
    def _build_graph(self):
        g = StateGraph(PipelineState)
        g.add_node("resolve", self._traced_node("resolve", self._resolve_node))
        g.add_node("retrieve", self._traced_node("retrieve", self._retrieve_node))
        g.add_node("generate", self._traced_node("generate", self._generate_node))
        g.add_node(
            "retry_generate",
            self._traced_node("retry_generate", self._generate_node),
        )  # same op, retry path
        g.add_node("degrade", self._traced_node("degrade", self._degrade_node))
        g.add_node("persist", self._traced_node("persist", self._persist_node))

        g.set_entry_point("resolve")
        g.add_edge("resolve", "retrieve")
        g.add_conditional_edges(
            "retrieve",
            self._after_retrieve,
            {"generate": "generate", "degrade": "degrade"},
        )
        g.add_conditional_edges(
            "generate",
            self._after_generate,
            {"persist": "persist", "retry": "retry_generate", "degrade": "degrade"},
        )
        g.add_conditional_edges(
            "retry_generate",
            self._after_generate,
            {"persist": "persist", "retry": "degrade", "degrade": "degrade"},
        )
        g.add_edge("degrade", "persist")
        g.add_edge("persist", END)
        return g.compile()

    def _traced_node(
        self,
        node: str,
        fn: Callable[[PipelineState], dict[str, Any]],
    ) -> Callable[[PipelineState], dict[str, Any]]:
        def wrapped(state: PipelineState) -> dict[str, Any]:
            started = perf_counter()
            try:
                output = fn(state)
            except Exception:
                self._emit_span(
                    node,
                    state,
                    {},
                    latency_ms=(perf_counter() - started) * 1000,
                    status="error",
                )
                raise
            self._emit_span(
                node,
                state,
                output,
                latency_ms=(perf_counter() - started) * 1000,
                status="error" if output.get("error") else "ok",
            )
            return output

        return wrapped

    def _emit_span(
        self,
        node: str,
        state: PipelineState,
        output: dict[str, Any],
        latency_ms: float,
        status: str,
    ) -> None:
        fields: dict[str, Any] = {
            "runId": output.get("runId") or state.get("runId"),
            "node": node,
            "latency_ms": round(latency_ms, 3),
            "status": status,
        }
        if node in {"generate", "retry_generate"}:
            fields["model_id"] = type(self._generator).__name__
        if state.get("urgent_short_circuit"):
            fields["urgent_short_circuit"] = True
            fields["gate_status"] = "urgent_short_circuit"
        if "guardrail_passed" in state:
            fields["guardrail_passed"] = state["guardrail_passed"]
        if slice_ := output.get("slice"):
            fields["contraindicated_count"] = len(slice_.contraindicatedExerciseIds)
        self._tracer.emit(build_span(node, fields))

    # ── nodes ───────────────────────────────────────────────────────────────────
    def _resolve_node(self, state: PipelineState) -> dict[str, Any]:
        terms = _extract_terms(state["ask"])
        resolved = self._resolver.resolve_terms(terms)
        return {"resolved": resolved, "retry_count": 0}

    def _retrieve_node(self, state: PipelineState) -> dict[str, Any]:
        slice_ = self._retriever.retrieve(
            member_id=state["memberId"],
            ask=state["ask"],
            resolved=state.get("resolved", []),
            practitioner_id=state["practitionerId"],
            role_id=state["roleId"],
            available_equipment=state.get("availableEquipment"),
        )
        return {"slice": slice_, "relevanceMode": _relevance_mode(slice_)}

    def _generate_node(self, state: PipelineState) -> dict[str, Any]:
        slice_ = state["slice"]
        try:
            workout = self._generator.generate_workout(slice_)
        except GuardrailViolation as exc:
            return {
                "error": f"guardrail_violation: {exc.violations}",
                "retry_count": state.get("retry_count", 0) + 1,
                "guardrail_passed": False,
            }
        except Exception as exc:  # noqa: BLE001 — LLM-down / SDK timeout / 5xx
            # The generator (LLM) is down. Record the failure on state and bump
            # retry_count so the conditional edge routes to degrade — never crash
            # out of the DAG, never fabricate a plan. This is the BUILD_PLAN
            # "mock LLM-down -> deterministic partial" contract.
            return {
                "error": f"generator_unavailable: {type(exc).__name__}: {exc}",
                "retry_count": state.get("retry_count", 0) + 1,
            }
        window = state.get("timeWindowMin") or DEFAULT_TIME_WINDOW_MIN
        relevance = state.get("relevanceMode", "graph_grounded")
        graph_grounded = relevance == "graph_grounded"
        # Graph-only auto-prescription (keeps the human-in-the-loop): ONLY a
        # graph_grounded slice ships as a confident plan (thinContext=False). A
        # strong_vector slice still SURFACES the safe candidates so the coach can
        # review + finalize, but is flagged thin / limited-relevance — never presented
        # as a graph-grounded auto-plan.
        response = self._assemble_response(
            slice_=slice_,
            workout=workout,
            recommendation=(
                "Personalized, injury-safe session built from graph-filtered "
                "candidates."
                if graph_grounded
                else "Limited-relevance — vector-similarity matches, not graph-selected; "
                "surfaced for the coach to review and finalize."
            ),
            thin=not graph_grounded,
            duration=duration_band(window),
            relevance=relevance,
        )
        return {
            "response": response,
            "retry_count": state.get("retry_count", 0) + 1,
            "guardrail_passed": True,
        }

    def _degrade_node(self, state: PipelineState) -> dict[str, Any]:
        """Deterministic partial — NEVER fabricate.

        Emits the graph-filtered candidate set (or empty) with an honest
        'synthesis unavailable — manual review' message. Reached on thin context
        OR after a failed retry of a safety-violating generation.
        """
        slice_ = state.get("slice")
        if slice_ is None:
            slice_ = self._empty_slice(state)
        response = self._assemble_response(
            slice_=slice_,
            workout=[],  # no synthesized plan
            recommendation="synthesis unavailable — manual review",
            thin=True,
        )
        return {"response": response}

    def _persist_node(self, state: PipelineState) -> dict[str, Any]:
        """Write ONE DecisionRun + ONE ProvenanceDecision via WriteGraph (PoLP)."""
        slice_ = state.get("slice") or self._empty_slice(state)
        response = state["response"]
        run_id = state.get("runId") or "run_" + uuid.uuid4().hex[:16]

        selected = [e.exerciseId for e in response.exercises]
        filtered = list(slice_.contraindicatedExerciseIds)

        decision_run = DecisionRun(
            runId=run_id,
            memberId=state["memberId"],
            promptText=state["ask"],
            createdAt=datetime.now(UTC).isoformat(),
            selectedExerciseIds=selected,
            filteredOutExerciseIds=filtered,
            usedRuleIds=[c.id for c in slice_.conditions],
            actorId=self._actor_id,
            actorType="agent",
            practitionerId=state["practitionerId"],
            roleId=state["roleId"],
        )

        # ONE ProvenanceDecision: about the top selection if any, else the first
        # filtered-out exercise (so a degraded run still records WHY).
        supported_by = [c.id for c in slice_.conditions]
        if selected:
            decision = ProvenanceDecision(
                decisionId="dec_" + uuid.uuid4().hex[:16],
                action="selected",
                rankScore=response.exercises[0].score,
                reasonText=(
                    f"Selected '{response.exercises[0].name}' — survived the "
                    "global contraindication closure and ranked top by "
                    "graph+vector retrieval."
                ),
                aboutExerciseId=selected[0],
                supportedByNodeIds=supported_by,
                roleId=state["roleId"],
            )
        elif filtered:
            decision = ProvenanceDecision(
                decisionId="dec_" + uuid.uuid4().hex[:16],
                action="filtered_out",
                reasonText=(
                    "No exercise selected; the deterministic closure excluded "
                    f"{len(filtered)} contraindicated exercise(s) for this "
                    "member's conditions."
                ),
                aboutExerciseId=filtered[0],
                supportedByNodeIds=supported_by,
                roleId=state["roleId"],
            )
        else:
            decision = ProvenanceDecision(
                decisionId="dec_" + uuid.uuid4().hex[:16],
                action="filtered_out",
                reasonText="Degraded run with no candidates; manual review required.",
                aboutExerciseId="",
                supportedByNodeIds=supported_by,
                roleId=state["roleId"],
            )

        writer = self._store.write()  # ONLY persist holds a writer (PoLP)
        writer.persist_decision_run(decision_run, [decision])

        response.runId = run_id
        return {"runId": run_id, "response": response}

    # ── conditional edge predicates ─────────────────────────────────────────────
    def _after_retrieve(self, state: PipelineState) -> str:
        """Route on the Hybrid grounding mode computed by `_retrieve_node`.

        `_relevance_mode` collapses the policy to graph_grounded | strong_vector |
        thin; only `thin` degrades. (Conditional edges can't mutate state, so the
        mode is computed in the node and merely consulted here.)
        """
        return "degrade" if state.get("relevanceMode", "thin") == "thin" else "generate"

    def _after_generate(self, state: PipelineState) -> str:
        """Defense-in-depth gate: refuse any plan referencing a contraindicated id.

        Also handles a DOWN generator: if generate raised (no `response` on
        state, an `error` sentinel set), route to `degrade` — a deterministic
        partial, never a crash and never a fabricated plan.
        """
        response = state.get("response")
        if response is None or state.get("error"):
            return "degrade"
        slice_ = state["slice"]
        contraindicated = set(slice_.contraindicatedExerciseIds)
        referenced = self._referenced_ids(response.workout)
        violations = referenced & contraindicated
        if violations:
            if state.get("retry_count", 0) <= MAX_RETRIES:
                return "retry"
            return "degrade"
        guard = self._guardrail_check(response)
        if not guard.passed:
            if state.get("retry_count", 0) <= MAX_RETRIES:
                return "retry"
            return "degrade"
        return "persist"

    # ── helpers ─────────────────────────────────────────────────────────────────
    @staticmethod
    def _referenced_ids(workout: list[WorkoutBlock]) -> set[str]:
        return {ex.exerciseId for block in workout for ex in block.exercises}

    def _assemble_response(
        self,
        slice_: RetrievedContextSlice,
        workout: list[WorkoutBlock],
        recommendation: str,
        thin: bool,
        duration: DurationBand | None = None,
        relevance: str = "thin",
    ) -> RecommendationResponse:
        filtered_out = self._filtered_out_entries(slice_)

        # v1.2 · three deterministic tracks over the ONE safe pool. On the degrade
        # path (no workout) there is nothing to band — emit no tracks and mirror
        # the (empty) generator output, preserving the honest manual-review shape.
        if not workout:
            in_plan = self._referenced_ids(workout)
            selected = [s for s in slice_.candidateExercises if s.exerciseId in in_plan]
            safety = SafetyFilterResult(
                passed=True,
                removedExerciseIds=list(slice_.contraindicatedExerciseIds),
                thinContext=thin,
                relevanceMode="thin" if thin else relevance,
            )
            return RecommendationResponse(
                recommendation=recommendation,
                workout=workout,
                exercises=selected,
                explanation=self._build_explanation(slice_, selected),
                filteredOut=filtered_out,
                runId=None,  # set in persist
                safety=safety,
                tracks=[],
                productDisclaimer=PRODUCT_DISCLAIMER,
            )

        rec_id, reason = default_track(self._read, slice_.memberId)
        tracks = [
            self._build_track(slice_, band_id, recommended=(band_id == rec_id),
                              reason=reason if band_id == rec_id else None,
                              duration=duration, relevance=relevance, thin=thin)
            for band_id in TRACK_ORDER
        ]
        recommended = next(t for t in tracks if t.recommended)

        return RecommendationResponse(
            recommendation=recommendation,
            # Back-compat: top-level fields MIRROR the recommended track.
            workout=recommended.workout,
            exercises=recommended.exercises,
            explanation=recommended.explanation,
            filteredOut=filtered_out,
            runId=None,  # set in persist
            safety=recommended.safety,
            tracks=tracks,
            productDisclaimer=PRODUCT_DISCLAIMER,
        )

    def _build_track(
        self,
        slice_: RetrievedContextSlice,
        band_id: TrackId,
        recommended: bool,
        reason: str | None,
        duration: DurationBand | None,
        relevance: str,
        thin: bool,
    ) -> WorkoutTrack:
        """One track: band-ordered SAME safe pool, band prescription sized to the
        duration window, RE-ASSERTED closure (0 contraindicated) + its OWN
        GraphPath-backed explanation."""
        band = BANDS[band_id]
        ordered = select_for_band(self._read, slice_.candidateExercises, band)
        blocks = band_blocks(ordered, band, duration)

        # RE-ASSERT the crown-jewel closure for THIS track: no placed exercise may
        # be in the contraindicated set. Defense-in-depth — the pool is already
        # safe, but the track refuses to ship a violation regardless.
        contraindicated = set(slice_.contraindicatedExerciseIds)
        placed = self._referenced_ids(blocks)
        if placed & contraindicated:
            raise AssertionError(
                f"track '{band_id}' leaked a contraindicated exercise — "
                "safety closure bypassed"
            )

        selected = [s for s in ordered if s.exerciseId in placed]
        return WorkoutTrack(
            id=band_id,
            label=band.label,
            rpeTarget=band.rpe_target,
            recommended=recommended,
            recommendationReason=reason,
            workout=blocks,
            exercises=selected,
            explanation=self._build_explanation(slice_, selected),
            safety=SafetyFilterResult(
                passed=True,
                removedExerciseIds=list(slice_.contraindicatedExerciseIds),
                thinContext=thin,
                relevanceMode=relevance,
            ),
        )

    @staticmethod
    def _guardrail_check(response: RecommendationResponse):
        texts = [response.recommendation]
        for claim in response.explanation.claims:
            texts.append(claim.text)
        return scan_response_texts(*texts)

    # ── A2-R5 · GraphPath-backed explanation trace ──────────────────────────────
    def _build_explanation(
        self,
        slice_: RetrievedContextSlice,
        selected: list,
    ) -> ExplanationTrace:
        """Build the explanation as graph-backed claims (A2-R5).

        EVERY claim is `supportedBy` a NON-EMPTY GraphPath (nodes + edges) so the
        explanation traces to graph RELATIONSHIPS, not prose:

          * one claim PER SELECTED exercise — the supporting path is the
            retrieval provenance hop that put it on the safe menu
            (Exercise -USES_PATTERN/STRESSES/AFFECTS_REGION-> concept).
          * one claim PER EXCLUDED (contraindicated) exercise — the supporting
            path is the contraindication closure relationship that removed it
            (Exercise -USES_PATTERN/STRESSES/AFFECTS_REGION-> the
            CONTRAINDICATES/SENSITIZES target, or the BILATERAL_PAIR hop).

        Claims whose supporting path has no graph edge are dropped — a claim with
        no relationship is prose, and A2-R5 forbids it.
        """
        claims: list[ExplanationClaim] = []

        # Index the retrieval provenance paths by the exercise they explain so a
        # SELECTED claim reuses the real traversal that justified the candidate.
        selected_paths = self._selected_paths_by_exercise(slice_)
        for sx in selected:
            # Prefer the retrieval provenance hop (resolved-concept traversal);
            # fall back to the exercise's own catalog relationship so a
            # vector-only candidate still traces to a graph edge (never prose).
            path = selected_paths.get(sx.exerciseId) or self._selection_path(
                sx.exerciseId
            )
            if not path.edges:
                continue
            claims.append(
                ExplanationClaim(
                    text=(
                        f"Selected '{sx.name}' — it survived the global "
                        "contraindication closure and is grounded in the graph: "
                        f"{path.summary}."
                    ),
                    supportedBy=path,
                )
            )

        # One claim per excluded exercise, each backed by a real closure edge.
        for ex_id in slice_.contraindicatedExerciseIds:
            path = self._contraindication_path(ex_id)
            if not path.edges:
                continue
            ex = self._read.get_node(ex_id)
            name = self._node_name(ex, ex_id)
            claims.append(
                ExplanationClaim(
                    text=(
                        f"Excluded '{name}' — the deterministic safety closure "
                        f"removed it: {path.summary}."
                    ),
                    supportedBy=path,
                )
            )

        return ExplanationTrace(claims=claims)

    @staticmethod
    def _node_name(node, fallback: str) -> str:
        if node is None:
            return fallback
        return str(node.props.get("name") or node.props.get("label") or fallback)

    @staticmethod
    def _selected_paths_by_exercise(
        slice_: RetrievedContextSlice,
    ) -> dict[str, GraphPath]:
        """Map exerciseId -> a retrieval provenance path that explains it.

        Two path shapes reach the slice:
          * a graph-hop path (Exercise -edge-> concept): the SELECTED exercise is
            the head node (`nodes[0]`).
          * a substitution path (original -REQUIRES-> missing ; substitute
            -USES_PATTERN-> shared): the SELECTED exercise is the SUBSTITUTE
            (`nodes[1]`), NOT the equipment-blocked original at the head. Keying
            it by the head would file it under an id that is never selected, so
            the substitution claim ('requires unavailable equipment') would be
            lost and `_build_explanation` would fall back to a generic claim.

        A substitute also engages concepts directly, so it has BOTH a graph-hop
        path and a substitution path. The substitution path is the load-bearing
        explanation (why this exercise replaced an equipment-blocked one), so it
        WINS for that id over a generic hop.
        """
        by_ex: dict[str, GraphPath] = {}
        for path in slice_.provenance:
            if not path.nodes or not path.edges:
                continue
            is_sub = "requires unavailable equipment" in (path.summary or "")
            if is_sub:
                key = path.nodes[1] if len(path.nodes) > 1 else path.nodes[0]
            else:
                key = path.nodes[0]
            if key.type != "Exercise":
                continue
            existing = by_ex.get(key.id)
            existing_is_sub = existing is not None and (
                "requires unavailable equipment" in (existing.summary or "")
            )
            # First write wins, EXCEPT a substitution path overrides a prior hop.
            if existing is None or (is_sub and not existing_is_sub):
                by_ex[key.id] = path
        return by_ex

    def _selection_path(self, ex_id: str) -> GraphPath:
        """Fallback graph grounding for a SELECTED exercise with no provenance hop.

        Traces the exercise's own catalog relationship (USES_PATTERN / TARGETS /
        STRESSES) so the claim is backed by a real edge even when the candidate
        was surfaced by the vector mode rather than a resolved-concept traversal.
        """
        ex = self._read.get_node(ex_id)
        ex_name = self._node_name(ex, ex_id)
        for edge_type in ("USES_PATTERN", "TARGETS", "STRESSES"):
            for edge in self._read.out_edges(ex_id, edge_type):
                target = self._read.get_node(edge.to)
                nodes = [n for n in (ex, target) if n is not None]
                tgt_name = self._node_name(target, edge.to)
                return GraphPath(
                    nodes=nodes,
                    edges=[edge],
                    summary=f"{ex_name} -{edge_type}-> {tgt_name}",
                )
        return GraphPath(
            nodes=[ex] if ex is not None else [],
            edges=[],
            summary=f"{ex_name} (no catalog relationship)",
        )

    def _contraindication_path(self, ex_id: str) -> GraphPath:
        """Build a NON-EMPTY GraphPath for WHY an exercise is contraindicated.

        Traces the exercise's own closure-relevant relationship: the first of
        USES_PATTERN / STRESSES / AFFECTS_REGION it carries (the load the closure
        keyed on), else a BILATERAL_PAIR hop (excluded only as a paired side).
        The path always carries the relationship edge — never an edgeless node.
        """
        ex = self._read.get_node(ex_id)
        ex_name = self._node_name(ex, ex_id)

        for edge_type in ("USES_PATTERN", "STRESSES", "AFFECTS_REGION"):
            for edge in self._read.out_edges(ex_id, edge_type):
                target = self._read.get_node(edge.to)
                nodes = [n for n in (ex, target) if n is not None]
                tgt_name = self._node_name(target, edge.to)
                return GraphPath(
                    nodes=nodes,
                    edges=[edge],
                    summary=(
                        f"{ex_name} -{edge_type}-> {tgt_name}, which the member's "
                        "condition contraindicates (CONTRAINDICATES / SENSITIZES "
                        "∪ BILATERAL_PAIR ∪ PART_OF)"
                    ),
                )

        # Reached only as the paired side of an excluded bilateral exercise.
        for edge in self._read.out_edges(ex_id, "BILATERAL_PAIR"):
            pair = self._read.get_node(edge.to)
            nodes = [n for n in (ex, pair) if n is not None]
            pair_name = self._node_name(pair, edge.to)
            return GraphPath(
                nodes=nodes,
                edges=[edge],
                summary=(
                    f"{ex_name} -BILATERAL_PAIR-> {pair_name}; excluded as the "
                    "paired side of a contraindicated exercise"
                ),
            )

        # No outgoing closure edge (should not happen for a closure member) —
        # return an edgeless path; _build_explanation drops edgeless claims.
        return GraphPath(
            nodes=[ex] if ex is not None else [],
            edges=[],
            summary=f"{ex_name} excluded by the global safety closure",
        )

    def _filtered_out_entries(
        self, slice_: RetrievedContextSlice
    ) -> list[FilteredOutEntry]:
        """Provenance of exclusions: each contraindicated id with its closure path."""
        entries: list[FilteredOutEntry] = []
        for ex_id in slice_.contraindicatedExerciseIds:
            ex = self._read.get_node(ex_id)
            name = (
                str(ex.props.get("name") or ex.props.get("label") or ex_id)
                if ex is not None
                else ex_id
            )
            path_nodes = [ex] if ex is not None else []
            entries.append(
                FilteredOutEntry(
                    exerciseId=ex_id,
                    reason=(
                        f"'{name}' contraindicated by the deterministic closure "
                        "over the member's conditions (CONTRAINDICATES / "
                        "SENSITIZES ∪ BILATERAL_PAIR ∪ PART_OF)."
                    ),
                    path=GraphPath(
                        nodes=path_nodes,
                        edges=[],
                        summary=f"{name} excluded by global safety closure",
                    ),
                )
            )
        return entries

    def _empty_slice(self, state: PipelineState) -> RetrievedContextSlice:
        from kg.models import RetrievalStats

        return RetrievedContextSlice(
            memberId=state["memberId"],
            practitionerId=state["practitionerId"],
            roleId=state["roleId"],
            resolved=state.get("resolved", []),
            conditions=[],
            contraindicatedExerciseIds=[],
            candidateExercises=[],
            provenance=[],
            retrieval=RetrievalStats(graphHops=0, vectorMatches=0),
        )

    # ── entry point ───────────────────────────────────────────────────────────
    def run(
        self,
        request: RecommendationRequest,
        practitioner_id: str,
        role_id: str,
    ) -> RecommendationResponse:
        """Run the pipeline for one request. practitionerId/roleId are bound by
        the CALLER from the session (anti-IDOR) — never from the client/LLM."""
        run_id = "run_" + uuid.uuid4().hex[:16]

        if is_urgent_symptom(request.ask):
            self._tracer.emit(
                build_span(
                    "urgent_guard",
                    {
                        "runId": run_id,
                        "node": "urgent_guard",
                        "status": "ok",
                        "urgent_short_circuit": True,
                        "gate_status": "urgent_short_circuit",
                        "guardrail_passed": True,
                    },
                )
            )
            return self._emergency_response(request, practitioner_id, role_id, run_id)

        # Equipment override (labels) -> node ids, replacing the owned set for
        # this session's eligibility + substitution. Safety is unaffected.
        available_equipment = (
            {equipment_id(label) for label in request.availableEquipment}
            if request.availableEquipment is not None
            else None
        )
        initial: PipelineState = {
            "memberId": request.memberId,
            "practitionerId": practitioner_id,
            "roleId": role_id,
            "ask": request.ask,
            "timeWindowMin": request.timeWindowMin,
            "availableEquipment": available_equipment,
            "runId": run_id,
            "retry_count": 0,
            "error": None,
            "urgent_short_circuit": False,
            "guardrail_passed": True,
        }
        final = self._graph.invoke(initial)
        return final["response"]

    def _emergency_response(
        self,
        request: RecommendationRequest,
        practitioner_id: str,
        role_id: str,
        run_id: str,
    ) -> RecommendationResponse:
        """Urgent symptom short-circuit — no workout generation."""
        response = RecommendationResponse(
            recommendation=EMERGENCY_DISCLAIMER,
            workout=[],
            exercises=[],
            explanation=ExplanationTrace(claims=[]),
            filteredOut=[],
            runId=run_id,
            safety=SafetyFilterResult(
                passed=True,
                removedExerciseIds=[],
                thinContext=True,
            ),
            productDisclaimer=PRODUCT_DISCLAIMER,
        )
        decision_run = DecisionRun(
            runId=run_id,
            memberId=request.memberId,
            promptText=request.ask,
            createdAt=datetime.now(UTC).isoformat(),
            selectedExerciseIds=[],
            filteredOutExerciseIds=[],
            usedRuleIds=[],
            actorId=self._actor_id,
            actorType="agent",
            practitionerId=practitioner_id,
            roleId=role_id,
        )
        decision = ProvenanceDecision(
            decisionId="dec_" + uuid.uuid4().hex[:16],
            action="filtered_out",
            reasonText="Urgent symptom detected — emergency disclaimer; no workout synthesized.",
            aboutExerciseId="",
            supportedByNodeIds=[],
            roleId=role_id,
        )
        self._store.write().persist_decision_run(decision_run, [decision])
        return response


def recommend(
    store: GraphStore,
    request: RecommendationRequest,
    practitioner_id: str = "prac_coach_sam",
    role_id: str = "role_coach",
    generator: Generator | None = None,
    tracer: Tracer | None = None,
) -> RecommendationResponse:
    """Convenience wrapper: build the pipeline and run one request."""
    pipeline = RecommendationPipeline(store, generator=generator, tracer=tracer)
    return pipeline.run(request, practitioner_id=practitioner_id, role_id=role_id)
