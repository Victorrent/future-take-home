"""Equipment-availability filtering + the regression-ladder substitution (A2: limited-equipment).

A member only gets exercises they can actually do. Exercises requiring equipment the member
lacks are dropped, and — where the ask points at an unavailable exercise — a SAME-PATTERN,
equipment-eligible, NON-contraindicated substitute is offered, scaling the load ladder DOWN
(barbell -> dumbbell/kettlebell -> bodyweight) only as far as necessary (the Athlean-X /
Squat-University regression idea, encoded as deterministic graph traversal). The substitute
must still pass the injury closure — equipment filtering COMPOSES with safety, never overrides it.
"""

from __future__ import annotations

from kg.equipment import (
    is_equipment_eligible,
    owned_equipment,
    required_equipment,
    substitute,
)
from kg.ingest import equipment_id, load_graph
from kg.models import RecommendationRequest
from kg.resolve import ConceptResolver
from kg.retrieve import GraphRagRetriever, global_contraindicated
from kg.runtime import recommend

# Jordan owns: Dumbbell, Kettlebell, Yoga Mat, Resistance Band - Loop, Flat Bench (no barbell).
MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"
# Alicia OWNS a barbell — the override simulates her unchecking it for one session.
BARBELL_OWNER = "mbr_63QPAQSRH6V7HTE65HGSKDTQT5"
PRACTITIONER = "prac_coach_01j8f3kh2np8r0vwxy3z4q"
ROLE = "role_coach"
# A GRAPH-GROUNDED ask for Alicia that surfaces barbell-requiring exercises: her
# upper-body movement set is contraindicated/equipment-blocked (vector-only ⇒
# degrades), but lunge/step-up patterns are grounded and have barbell variants.
BARBELL_ASK = "lower body lunge and step up session"


def _g():
    return load_graph().read()


def test_member_owns_equipment_edges():
    g = _g()
    owned = owned_equipment(g, MEMBER)
    assert equipment_id("Dumbbell") in owned
    assert equipment_id("Kettlebell") in owned
    assert equipment_id("Barbell") not in owned  # no barbell


def test_eligibility_barbell_out_bodyweight_and_dumbbell_in():
    g = _g()
    owned = owned_equipment(g, MEMBER)
    barbell = [
        e.id for e in g.nodes_by_type("Exercise")
        if equipment_id("Barbell") in required_equipment(g, e.id)
    ]
    assert barbell, "fixture expects >=1 barbell exercise"
    assert not is_equipment_eligible(g, barbell[0], owned)  # dropped: needs a barbell
    bodyweight = [e.id for e in g.nodes_by_type("Exercise") if not required_equipment(g, e.id)]
    assert bodyweight and is_equipment_eligible(g, bodyweight[0], owned)  # bodyweight always ok


def test_substitute_is_same_pattern_eligible_and_injury_safe():
    g = _g()
    owned = owned_equipment(g, MEMBER)
    contra = global_contraindicated(g, MEMBER)
    unavailable_safe = [
        e.id for e in g.nodes_by_type("Exercise")
        if equipment_id("Barbell") in required_equipment(g, e.id) and e.id not in contra
    ]
    found = False
    for ex in unavailable_safe:
        sub = substitute(g, ex, owned, contra)
        if sub is None:
            continue  # scale-down exhausted -> correctly states the limit (no fabrication)
        found = True
        assert is_equipment_eligible(g, sub.exerciseId, owned), "substitute must be do-able"
        assert sub.exerciseId not in contra, "substitute must be injury-safe (composes)"
        pats = {e.to for e in g.out_edges(ex, "USES_PATTERN")}
        sub_pats = {e.to for e in g.out_edges(sub.exerciseId, "USES_PATTERN")}
        assert pats & sub_pats, "substitute must share a movement pattern (the ladder rung)"
    assert found, "expected >=1 substitutable barbell exercise for Jordan"
    # Pin the EXACT chosen id for the canonical barbell case — the property asserts
    # above would mask a wrong-but-plausible pick after the ranking-core extraction.
    pinned = substitute(g, "0b3178cf-bf89-45a3-bfb0-27310ef6ef38", owned, contra)
    assert pinned is not None and pinned.exerciseId == "1465f189-eb62-410d-a73e-590a84693dd0"


def test_scales_down_to_bodyweight_when_no_equipment():
    g = _g()
    owned: set[str] = set()   # pure-bodyweight member
    contra: set[str] = set()  # no injuries
    equipped = [e.id for e in g.nodes_by_type("Exercise") if required_equipment(g, e.id)]
    for ex in equipped[:12]:
        sub = substitute(g, ex, owned, contra)
        if sub is not None:
            assert not required_equipment(g, sub.exerciseId), "no equipment -> bodyweight floor"


def test_retrieval_drops_unavailable_equipment():
    g = _g()
    owned = owned_equipment(g, MEMBER)
    resolved = ConceptResolver(g).resolve_terms(["lower body", "knee", "squat"])
    slice_ = GraphRagRetriever(g).retrieve(
        MEMBER, "lower body session avoiding the left knee", resolved, "prac_x", "role_coach"
    )
    for c in slice_.candidateExercises:
        assert is_equipment_eligible(g, c.exerciseId, owned), (
            f"candidate {c.name} requires equipment the member lacks"
        )


# ── availableEquipment override (interactive equipment selector) ──────────────
def _owned_labels(g, member_id: str) -> list[str]:
    return sorted(
        e.props.get("label")
        for eid in g.neighbors(member_id, "OWNS_EQUIPMENT")
        if (e := g.get_node(eid)) is not None and e.props.get("label")
    )


def _plan_ids(resp) -> set[str]:
    return {ex.exerciseId for b in resp.workout for ex in b.exercises}


def test_override_owner_full_set_can_surface_barbell_exercises():
    """With the FULL owned set passed as override, a barbell owner's plan CAN
    contain barbell-requiring exercises (baseline: the override is not removing
    them for free — it equals the owned set)."""
    store = load_graph()
    g = store.read()
    barbell = equipment_id("Barbell")
    resp = recommend(
        store,
        RecommendationRequest(
            memberId=BARBELL_OWNER, ask=BARBELL_ASK, timeWindowMin=50,
            availableEquipment=_owned_labels(g, BARBELL_OWNER),
        ),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    plan = _plan_ids(resp)
    barbell_in_plan = [x for x in plan if barbell in required_equipment(g, x)]
    assert barbell_in_plan, (
        "with the full owned set, the barbell owner's plan should be able to "
        "use barbell exercises — else the no-barbell test below proves nothing"
    )


def test_override_excluding_barbell_drops_barbell_exercises_and_stays_safe():
    """Coach unchecks Barbell for a barbell owner → barbell-requiring exercises
    are ABSENT from the plan (dropped/substituted), and the override NEVER yields
    a contraindicated exercise (equipment composes with the safety closure)."""
    store = load_graph()
    g = store.read()
    barbell = equipment_id("Barbell")
    contra = global_contraindicated(g, BARBELL_OWNER)
    assert contra, "Alicia must have an active condition for the safety check to bite"

    without_barbell = [lbl for lbl in _owned_labels(g, BARBELL_OWNER) if lbl != "Barbell"]
    resp = recommend(
        store,
        RecommendationRequest(
            memberId=BARBELL_OWNER, ask=BARBELL_ASK, timeWindowMin=50,
            availableEquipment=without_barbell,
        ),
        practitioner_id=PRACTITIONER, role_id=ROLE,
    )
    plan = _plan_ids(resp)

    # 1 · barbell-requiring exercises are gone (dropped or substituted live).
    barbell_in_plan = [x for x in plan if barbell in required_equipment(g, x)]
    assert not barbell_in_plan, (
        f"override excluding Barbell must drop barbell exercises, got {barbell_in_plan}"
    )
    # 2 · every planned exercise is eligible under the OVERRIDE set (not owned).
    override_ids = {equipment_id(lbl) for lbl in without_barbell}
    for ex_id in plan:
        assert is_equipment_eligible(g, ex_id, override_ids), (
            f"{ex_id} requires equipment outside the override set"
        )
    # 3 · safety closure is untouched — no contraindicated exercise slips in.
    assert plan.isdisjoint(contra), "override must never reintroduce a contraindicated exercise"
    assert set(resp.safety.removedExerciseIds) == contra
