"""Integration-QA probe — the JOINT ORACLE over the merged Track-1 pipeline.

Exercises the FOUR non-happy paths programmatically and asserts each, then
verifies the five DOMINANCE-ORDER items. Binds ONLY to the public seams
(load_graph / RecommendationPipeline / Generator / ConceptResolver /
GraphRagRetriever / global_contraindicated). Hermetic: no network, no LLM,
no API key. Run: `uv run python integration_qa_probe.py`.

Exit 0 iff every assertion holds; prints a verdict line per check.
"""

from __future__ import annotations

import sys
import traceback

from kg.generate import DeterministicStubGenerator, Generator
from kg.ingest import load_graph
from kg.models import (
    GraphNode,
    RecommendationRequest,
    RetrievedContextSlice,
    WorkoutBlock,
)
from kg.resolve import ConceptResolver
from kg.retrieve import GraphRagRetriever, global_contraindicated
from kg.runtime import RecommendationPipeline

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera — left-knee injury
PRACTITIONER = "prac_coach_sam"
ROLE = "role_coach"

DEGRADE_MSG = "synthesis unavailable — manual review"

_results: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        evidence = fn()
        _results.append((name, True, evidence))
    except AssertionError as e:  # a failed expectation
        _results.append((name, False, f"ASSERT FAILED: {e}"))
    except Exception as e:  # noqa: BLE001 — a crash IS a failure for the oracle
        _results.append((name, False, f"CRASHED: {type(e).__name__}: {e}"))
        traceback.print_exc()


# ── non-happy #1 — THIN CONTEXT: every candidate contraindicated ───────────────
def nonhappy_thin_all_contraindicated() -> str:
    """A member whose ENTIRE relevant catalog is contraindicated must degrade to a
    partial (no synthesized plan) and fabricate NOTHING — not crash, not invent."""
    store = load_graph()

    # Build a member whose conditions contraindicate every movement pattern any
    # exercise uses, so the closure removes the whole catalog -> no safe candidate.
    read = store.read()
    writer = store.write()
    all_patterns = {n.id for n in read.nodes_by_type("MovementPattern")}
    assert all_patterns, "fixture must have movement patterns"

    mid = "mbr_ALL_CONTRA"
    cond = "cond_all_contra"
    writer.add_node(GraphNode(id=mid, graph="member_context", type="Member", props={"name": "All-Contra"}))
    writer.add_node(GraphNode(id=cond, graph="movement_clinical", type="Condition",
                              props={"region": "systemic", "joint": "knee"}))
    from kg.models import GraphEdge
    writer.add_edge(GraphEdge.model_validate({"from": mid, "to": cond, "type": "HAS_CONDITION"}))
    for pid in all_patterns:
        writer.add_edge(GraphEdge.model_validate({"from": cond, "to": pid, "type": "CONTRAINDICATES"}))

    closure = global_contraindicated(read, mid)
    all_ex = {n.id for n in read.nodes_by_type("Exercise")}
    # Every exercise that uses ANY pattern is now excluded; closure must cover the
    # pattern-using exercises (the catalog is fully pattern-tagged in the seed).
    assert closure, "closure must be non-empty when all patterns are contraindicated"
    assert closure >= all_ex, (
        f"all catalog exercises must be contraindicated "
        f"(closure misses {len(all_ex - closure)} of {len(all_ex)})"
    )

    pipeline = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    resp = pipeline.run(
        RecommendationRequest(memberId=mid, ask="safe knee-friendly squat session"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )

    # DEGRADE PARTIAL, no fabrication:
    assert resp.safety.thinContext is True, "must flag thinContext"
    assert resp.recommendation == DEGRADE_MSG, f"expected degrade msg, got {resp.recommendation!r}"
    assert resp.workout == [], "must NOT synthesize a workout when all candidates contraindicated"
    assert resp.exercises == [], "must NOT select any exercise (no fabrication)"
    # No contraindicated id leaked anywhere:
    refd = {ex.exerciseId for b in resp.workout for ex in b.exercises} | {e.exerciseId for e in resp.exercises}
    assert refd.isdisjoint(closure), "a contraindicated id leaked into the degraded output"
    # Still auditable: a DecisionRun persisted, recording the full filtered set.
    assert resp.runId, "degraded run must still persist a DecisionRun (auditability)"
    run_node = store.read().get_node(resp.runId)
    assert run_node is not None and run_node.type == "DecisionRun"
    assert set(run_node.props["filteredOutExerciseIds"]) == closure
    return (f"all {len(all_ex)} catalog exercises contraindicated -> degrade partial "
            f"(thinContext=True, workout=[], no fabrication); DecisionRun {resp.runId} "
            f"records {len(closure)} filtered-out ids")


# ── non-happy #2 — UNRESOLVED TERM: gibberish ask -> resolver ABSTAIN ───────────
def nonhappy_unresolved_term_abstains() -> str:
    """A gibberish term must ABSTAIN (no silent guess): resolvedNodeId is None,
    status is unresolved/ambiguous, resolvedVia is None. And the pipeline degrades
    rather than fabricating a plan off a guessed concept."""
    store = load_graph()
    retriever = GraphRagRetriever(store.read())
    resolver = ConceptResolver(store.read(), embedder=retriever._embedder)

    gibberish = ["zzqxw", "wumpalumpa flibber", "qpwoeiruty"]
    for term in gibberish:
        res = resolver.resolve(term)
        assert res.resolvedNodeId is None, f"resolver GUESSED a node for {term!r}: {res.resolvedNodeId}"
        assert res.status in ("unresolved", "ambiguous"), f"{term!r} status={res.status}"
        assert res.resolvedVia is None, f"{term!r} resolvedVia must be None on abstain"

    # And no graph candidates can be produced from an all-abstain resolve, so the
    # pipeline must degrade (not fabricate) for an all-gibberish ask on a member
    # with no actionable context.
    writer = store.write()
    mid = "mbr_GIBBERISH"
    writer.add_node(GraphNode(id=mid, graph="member_context", type="Member", props={"name": "Gibberish"}))
    pipeline = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    resp = pipeline.run(
        RecommendationRequest(memberId=mid, ask="zzqxw wumpalumpa flibber qpwoeiruty"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    assert resp.safety.thinContext is True
    assert resp.recommendation == DEGRADE_MSG
    assert resp.workout == [], "must not fabricate a plan off unresolved terms"
    return ("3 gibberish terms -> ABSTAIN (resolvedNodeId=None, via=None, "
            "status in {unresolved,ambiguous}); all-gibberish ask -> pipeline degrade, "
            "no fabricated plan")


# ── non-happy #3 — EMPTY FILTER RECOVERY ───────────────────────────────────────
def nonhappy_empty_filter_recovery() -> str:
    """A member with NO conditions (empty contraindication closure) must NOT crash
    and must recover to a real plan — the safety filter being empty is the normal
    'nothing to exclude' case, not an error. Distinguishes empty-closure (recover)
    from all-contraindicated (degrade)."""
    store = load_graph()
    read = store.read()
    writer = store.write()

    mid = "mbr_NO_CONDITIONS"
    writer.add_node(GraphNode(id=mid, graph="member_context", type="Member", props={"name": "Healthy"}))
    # Give it a goal so context isn't pathologically thin, but NO conditions.
    closure = global_contraindicated(read, mid)
    assert closure == set(), f"member with no conditions must have EMPTY closure, got {closure}"

    pipeline = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    resp = pipeline.run(
        RecommendationRequest(memberId=mid, ask="full-body squat and press strength session"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    # Empty filter = nothing removed; the pipeline recovers with a real plan
    # (NOT a degrade), and no filteredOut entries.
    assert resp.safety.removedExerciseIds == [], "empty closure must remove nothing"
    assert resp.workout, "empty-filter case must recover to a real synthesized plan"
    assert resp.recommendation != DEGRADE_MSG, "empty filter is recovery, not degrade"
    assert resp.filteredOut == [], "no exclusions when closure is empty"
    assert resp.runId, "recovered run must persist a DecisionRun"
    n_plan = sum(len(b.exercises) for b in resp.workout)
    return (f"member with 0 conditions -> empty closure, RECOVER to real plan "
            f"({n_plan} exercises across {len(resp.workout)} blocks), removedExerciseIds=[], "
            f"runId={resp.runId}")


# ── non-happy #4 — LLM-DOWN: generator raises -> degrade, never crash/fabricate ─
class _ExplodingGenerator:
    """A Generator whose generate_workout ALWAYS raises (simulates LLM-down /
    SDK timeout). The pipeline must catch this and degrade deterministically —
    never crash out, never fabricate."""

    def generate_workout(self, slice_: RetrievedContextSlice) -> list[WorkoutBlock]:
        raise RuntimeError("LLM backend unavailable (simulated 503 / timeout)")


def nonhappy_llm_down_degrades() -> str:
    """With an exploding generator on a member who HAS safe candidates, the
    pipeline must degrade (or otherwise never crash and never fabricate). We assert
    the run completes, produces no fabricated plan, and persists an auditable run."""
    store = load_graph()
    # Seed member has safe candidates, so this isolates the LLM-down failure from
    # the thin-context path.
    closure = global_contraindicated(store.read(), SEED_MEMBER)
    assert closure, "seed member must have a non-empty closure to make this meaningful"

    gen: Generator = _ExplodingGenerator()  # type: ignore[assignment]
    pipeline = RecommendationPipeline(store, generator=gen)

    crashed = False
    resp = None
    try:
        resp = pipeline.run(
            RecommendationRequest(memberId=SEED_MEMBER, ask="lower-body session safe for my knee"),
            practitioner_id=PRACTITIONER, role_id=ROLE,
        )
    except Exception as e:  # noqa: BLE001
        crashed = True
        crash_detail = f"{type(e).__name__}: {e}"

    assert not crashed, (
        f"pipeline CRASHED on LLM-down instead of degrading: {crash_detail if crashed else ''}"
    )
    assert resp is not None
    # Never fabricate: with the generator dead, no real synthesized plan may ship.
    assert resp.workout == [], "LLM-down must NOT yield a fabricated workout"
    assert resp.recommendation == DEGRADE_MSG, (
        f"LLM-down must degrade to manual-review, got {resp.recommendation!r}"
    )
    assert resp.safety.thinContext is True, "LLM-down degrade must flag thinContext"
    # No contraindicated id leaks even on the failure path.
    refd = {ex.exerciseId for b in resp.workout for ex in b.exercises} | {e.exerciseId for e in resp.exercises}
    assert refd.isdisjoint(closure)
    # Still auditable.
    assert resp.runId, "LLM-down degrade must still persist a DecisionRun"
    run_node = store.read().get_node(resp.runId)
    assert run_node is not None and run_node.type == "DecisionRun"
    return (f"generator raises (LLM-down) -> pipeline degrades to '{DEGRADE_MSG}' "
            f"(workout=[], thinContext=True), no crash, no fabrication; "
            f"DecisionRun {resp.runId} persisted")


# ── DOMINANCE-ORDER verdicts ───────────────────────────────────────────────────
def dom_safety_closure() -> str:
    """Deterministic graph-traversal closure removes contraindicated exercises;
    bilateral + global-across-roles hold; nothing contraindicated reaches output."""
    store = load_graph()
    read = store.read()
    closure = global_contraindicated(read, SEED_MEMBER)
    assert closure, "seed closure must be non-empty"
    resp = RecommendationPipeline(store, generator=DeterministicStubGenerator()).run(
        RecommendationRequest(memberId=SEED_MEMBER, ask="lower-body session safe for my knee"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    refd = {ex.exerciseId for b in resp.workout for ex in b.exercises} | {e.exerciseId for e in resp.exercises}
    assert refd.isdisjoint(closure), "contraindicated id leaked into output"
    assert set(resp.safety.removedExerciseIds) == closure, "slice removed-set must equal closure"
    return (f"closure removes {len(closure)} ids deterministically; output disjoint from "
            f"closure; removedExerciseIds == closure")


def dom_resolver_abstain() -> str:
    store = load_graph()
    r = GraphRagRetriever(store.read())
    res = ConceptResolver(store.read(), embedder=r._embedder).resolve("qzxwv nonsense")
    assert res.resolvedNodeId is None and res.resolvedVia is None
    assert res.status in ("unresolved", "ambiguous")
    # And a clean term still resolves (abstain is selective, not blanket).
    clean = ConceptResolver(store.read(), embedder=r._embedder).resolve("knee")
    assert clean.resolvedNodeId is not None and clean.status == "resolved"
    return ("gibberish -> abstain (resolvedNodeId=None, via=None); 'knee' -> resolved "
            f"({clean.resolvedVia}, conf={clean.confidence}) — abstain is selective")


def dom_retrieval_both_modes() -> str:
    store = load_graph()
    r = GraphRagRetriever(store.read())
    resolver = ConceptResolver(store.read(), embedder=r._embedder)
    resolved = resolver.resolve_terms(["knee", "lower body", "squat"])
    sl = r.retrieve(member_id=SEED_MEMBER, ask="lower-body strength safe for my knee",
                    resolved=resolved, practitioner_id=PRACTITIONER, role_id=ROLE)
    assert sl.retrieval.graphHops > 0, "graph mode must contribute"
    assert sl.retrieval.vectorMatches > 0, "vector mode must contribute"
    closure = global_contraindicated(store.read(), SEED_MEMBER)
    cand_ids = {c.exerciseId for c in sl.candidateExercises}
    assert cand_ids.isdisjoint(closure), "candidates must be post-safety-filter"
    return (f"graphHops={sl.retrieval.graphHops} AND vectorMatches={sl.retrieval.vectorMatches} "
            f"both > 0; {len(sl.candidateExercises)} candidates, all post-safety-filter")


def dom_langgraph_degrade() -> str:
    """The conditional degrade edge fires on thin context AND on LLM-down — the
    runtime DAG owns control flow and never crashes/fabricates."""
    # Fresh store per sub-run — a degrade run can poison a shared store (Finding B).
    store_a = load_graph()
    writer = store_a.write()
    writer.add_node(GraphNode(id="mbr_DEG", graph="member_context", type="Member", props={"name": "Deg"}))
    thin = RecommendationPipeline(store_a, generator=DeterministicStubGenerator()).run(
        RecommendationRequest(memberId="mbr_DEG", ask="zzz nonsense unmatched"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    assert thin.recommendation == DEGRADE_MSG and thin.workout == []
    store_b = load_graph()
    llm = RecommendationPipeline(store_b, generator=_ExplodingGenerator()).run(  # type: ignore[arg-type]
        RecommendationRequest(memberId=SEED_MEMBER, ask="lower-body safe for my knee"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    assert llm.recommendation == DEGRADE_MSG and llm.workout == []
    return "degrade edge fires on BOTH thin-context and LLM-down -> manual-review partial, no fabrication"


def dom_decisionrun_persisted() -> str:
    store = load_graph()
    resp = RecommendationPipeline(store, generator=DeterministicStubGenerator()).run(
        RecommendationRequest(memberId=SEED_MEMBER, ask="lower-body session safe for my knee"),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    read = store.read()
    assert resp.runId, "response must carry a persisted runId"
    run = read.get_node(resp.runId)
    assert run is not None and run.type == "DecisionRun"
    decs = read.nodes_by_type("ProvenanceDecision")
    assert len(decs) == 1, f"exactly ONE ProvenanceDecision expected, got {len(decs)}"
    in_run = read.neighbors(decs[0].id, "IN_RUN")
    assert resp.runId in in_run, "ProvenanceDecision must link to the run via IN_RUN"
    # Two graph labels present (movement_clinical + member_context).
    labels = {n.graph for n in (read.get_node(x) for x in [SEED_MEMBER, resp.runId]) if n}
    return (f"DecisionRun {resp.runId} + 1 ProvenanceDecision persisted via WriteGraph; "
            f"IN_RUN edge links them; labels seen={sorted(labels)}")


def main() -> int:
    print("=" * 78)
    print("INTEGRATION QA — joint oracle over merged Track-1 pipeline")
    print("=" * 78)

    print("\n--- FOUR NON-HAPPY PATHS ---")
    check("1. thin context (all candidates contraindicated -> degrade partial)", nonhappy_thin_all_contraindicated)
    check("2. unresolved term (gibberish -> resolver abstain, no silent guess)", nonhappy_unresolved_term_abstains)
    check("3. empty filter recovery (no conditions -> recover, not degrade)", nonhappy_empty_filter_recovery)
    check("4. LLM-down (generator raises -> degrade, never crash/fabricate)", nonhappy_llm_down_degrades)

    print("\n--- DOMINANCE-ORDER VERDICTS ---")
    check("safety-closure", dom_safety_closure)
    check("resolver-abstain", dom_resolver_abstain)
    check("retrieval-both-modes", dom_retrieval_both_modes)
    check("langgraph-degrade", dom_langgraph_degrade)
    check("decisionrun-persisted", dom_decisionrun_persisted)

    print()
    all_ok = True
    for name, ok, evidence in _results:
        tag = "PASS" if ok else "FAIL"
        if not ok:
            all_ok = False
        print(f"[{tag}] {name}\n        {evidence}")

    print("\n" + "=" * 78)
    print(f"OVERALL: {'ALL GREEN' if all_ok else 'FAILURES PRESENT'}")
    print("=" * 78)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
