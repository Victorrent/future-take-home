"""v1.2 — three workout tracks + the exercise mini-graph endpoint.

THE CROWN-JEWEL INVARIANT under test: all three tracks (de-load / standard /
progress) draw from the SAME safety-filtered candidate pool and each RE-ASSERTS
the contraindication closure — 0 contraindicated in EVERY track. Safety is NOT a
track axis. The tracks are DETERMINISTIC (no LLM picks the track or its
exercises). Exactly one track is recommended=true via the graph-default rule.

Hermetic: in-memory seed graph + the deterministic stub generator (no LLM/net).
"""

from __future__ import annotations

import kg.retrieve as retrieve_mod
from kg.exercise_graph import exercise_graph
from kg.generate import DeterministicStubGenerator
from kg.ingest import load_graph
from kg.models import RecommendationRequest
from kg.retrieve import global_contraindicated
from kg.runtime import RecommendationPipeline

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera — recovering left knee
PRACTITIONER = "prac_coach_sam"
ROLE = "role_coach"
# A GRAPH-GROUNDED ask for Jordan: upper-body movement patterns survive her knee
# closure, so the slice carries real graph candidates (not vector-only). The
# tracks feature is exercised on a genuinely grounded plan — the recommended
# track is still De-load (driven by her injury/sleep/adherence, not the ask).
GROUNDED_ASK = "upper body push and pull session"
# A knee-SAFE lower-body ask is, for Jordan, entirely vector-only (every
# graph-reachable knee-loading exercise is contraindicated) → degrades. Used by
# the closure-mutation test, where removing the closure makes those graph
# candidates survive and leak.
KNEE_ASK = "Build me a lower-body session that's safe for my knee"


def _run(store=None):
    store = store or load_graph()
    pipe = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    req = RecommendationRequest(memberId=SEED_MEMBER, ask=GROUNDED_ASK, timeWindowMin=50)
    return pipe.run(req, practitioner_id=PRACTITIONER, role_id=ROLE), store


def _placed_ids(track) -> set[str]:
    return {ex.exerciseId for b in track.workout for ex in b.exercises}


# ── (a) all 3 tracks present, each 0 contraindicated ──────────────────────────
def test_three_tracks_present_each_zero_contraindicated():
    resp, store = _run()
    contraindicated = global_contraindicated(store.read(), SEED_MEMBER)
    assert contraindicated, "seed member must have a non-empty closure (real exclusions)"

    assert {t.id for t in resp.tracks} == {"deload", "standard", "progress"}
    for t in resp.tracks:
        assert t.workout, f"track {t.id} must carry a real plan"
        placed = _placed_ids(t)
        selected = {e.exerciseId for e in t.exercises}
        # RE-ASSERT the closure: 0 contraindicated in EVERY track.
        assert placed.isdisjoint(contraindicated), f"track {t.id} leaked a contraindicated id"
        assert selected.isdisjoint(contraindicated), f"track {t.id} selected a contraindicated id"
        # Each track re-states the SAME removed set (safety reused, not re-derived).
        assert set(t.safety.removedExerciseIds) == contraindicated
        assert t.safety.passed is True

    # All three draw from the SAME safe pool (identical selected id SETS) — the
    # bands change the prescription, never the safety filter.
    id_sets = [frozenset(e.exerciseId for e in t.exercises) for t in resp.tracks]
    assert id_sets[0] == id_sets[1] == id_sets[2], "tracks must share ONE safe pool"


# ── (a · MUTATION-PROVE) break the closure -> a track leaks -> RED ────────────
def test_mutation_broken_closure_leaks_into_a_track(monkeypatch):
    """If the safety closure is neutralized (returns empty), contraindicated
    exercises reach the shared pool and leak into the tracks. This proves the
    leak-detection in (a) has teeth and that track safety RIDES the real closure
    — not a constant. With the closure intact the SAME assertion is green."""
    store = load_graph()
    real_contraindicated = global_contraindicated(store.read(), SEED_MEMBER)
    assert real_contraindicated

    # Mutate the closure at its source: retrieval now filters NOTHING, so the
    # slice's safe pool and `contraindicatedExerciseIds` both go empty.
    monkeypatch.setattr(retrieve_mod, "global_contraindicated", lambda g, m: set())

    pipe = RecommendationPipeline(store, generator=DeterministicStubGenerator())
    req = RecommendationRequest(memberId=SEED_MEMBER, ask=KNEE_ASK, timeWindowMin=50)
    resp = pipe.run(req, practitioner_id=PRACTITIONER, role_id=ROLE)

    leaked = any(
        _placed_ids(t) & real_contraindicated or
        {e.exerciseId for e in t.exercises} & real_contraindicated
        for t in resp.tracks
    )
    assert leaked, (
        "breaking the closure MUST leak a contraindicated exercise into a track; "
        "if this stays green, the closure isn't load-bearing for the tracks"
    )


# ── (b) exactly one recommended; De-load for Jordan + grounded reason ─────────
def test_exactly_one_recommended_default_is_deload_for_jordan():
    resp, _ = _run()
    recommended = [t for t in resp.tracks if t.recommended]
    assert len(recommended) == 1, "exactly ONE track may be recommended"
    rec = recommended[0]

    # Jordan: recovering knee + declining adherence + avg sleep < 6.5h -> De-load.
    assert rec.id == "deload"
    reason = rec.recommendationReason or ""
    # The reason cites her ACTUAL signals (grounded, not generic prose).
    assert "recovering" in reason
    assert "declining" in reason
    assert "sleep" in reason.lower()
    # Non-recommended tracks carry no reason.
    for t in resp.tracks:
        if not t.recommended:
            assert t.recommendationReason is None


# ── (b) the recommended track's bands for Jordan ──────────────────────────────
def test_track_bands_differentiate_by_prescription():
    resp, _ = _run()
    by_id = {t.id: t for t in resp.tracks}

    def main(t):
        return next(b for b in t.workout if b.phase == "main").exercises[0]

    dl, st, pr = main(by_id["deload"]), main(by_id["standard"]), main(by_id["progress"])
    # De-load eases load; progress is +1 set over standard; rest shrinks deload->progress.
    assert dl.sets == 2 and st.sets == 3 and pr.sets == st.sets + 1
    assert by_id["deload"].rpeTarget == "RPE 5-6"
    assert by_id["standard"].rpeTarget == "RPE 7"
    assert by_id["progress"].rpeTarget == "RPE 8"
    assert dl.rest != st.rest != pr.rest


# ── (c) tracks are deterministic (same request twice -> identical) ────────────
def test_tracks_deterministic_across_runs():
    resp1, _ = _run()
    resp2, _ = _run()
    # Identical everything except the per-run uuid runId.
    assert resp1.model_dump(exclude={"runId"}) == resp2.model_dump(exclude={"runId"})


# ── (e) back-compat: workout/explanation mirror the recommended track ─────────
def test_top_level_fields_mirror_recommended_track():
    resp, _ = _run()
    rec = next(t for t in resp.tracks if t.recommended)
    assert resp.workout == rec.workout
    assert resp.exercises == rec.exercises
    assert resp.explanation == rec.explanation
    assert resp.safety == rec.safety
    # The mirror is a real (non-degraded) plan with a graph-backed explanation.
    assert resp.workout and resp.explanation.claims


# ── (d) exercise mini-graph helper: >=2 nodes + edges, member-tagged ──────────
def test_exercise_graph_helper_returns_nodes_edges_and_tags_contraindication():
    g = load_graph().read()
    contraindicated = sorted(global_contraindicated(g, SEED_MEMBER))
    assert contraindicated

    # A contraindicated exercise: the exercise node AND its closure-keyed concept
    # neighbor are tagged contraindicated; a safe neighbor is not.
    eg = exercise_graph(g, contraindicated[0], SEED_MEMBER)
    assert eg is not None
    assert len(eg.nodes) >= 2 and eg.edges
    assert len(eg.nodes) <= 6, "neighborhood is capped at ~6 nodes"
    head = eg.nodes[0]
    assert head.id == contraindicated[0] and head.contraindicated is True
    assert any(n.contraindicated for n in eg.nodes[1:]), "a closure concept must be tagged"
    assert any(not n.contraindicated for n in eg.nodes[1:]), "a safe neighbor must exist"

    # Unknown exercise id -> None (the API maps to 404).
    assert exercise_graph(g, "ex_DOES_NOT_EXIST", SEED_MEMBER) is None
