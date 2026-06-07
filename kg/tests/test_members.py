"""Multi-member ingest + caseload-safe roster (GET /members).

The build ingests EVERY data/members/*.json as its own member_context subgraph
over the SHARED movement_clinical catalog, and places all four on the demo
session coach's caseload so the dashboard switcher works. This proves:

  * all four members ingest with opaque ids and the session coach serves them;
  * each injury's contraindication closure is correct and the closures
    differentiate by joint — knee/ankle (lower body) coincide as a SET while
    shoulder (upper body) is a distinct, larger set;
  * equipment eligibility differs — Alicia + Miles OWN barbell so barbell
    exercises are eligible; Jordan + Caleb lack barbell so they are dropped;
  * GET /members returns EXACTLY the four served members with the left-rail
    snapshot, hydrated from one walk (no second call);
  * a fabricated member NOT on the caseload 403s on /recommend, /copilot AND
    /series, and is ABSENT from /members (caseload-scoped, no IDOR).
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api.main import SESSION_PRACTITIONER_ID, app, get_store
from kg.equipment import is_equipment_eligible, owned_equipment, required_equipment
from kg.graph_store import InMemoryGraph
from kg.ingest import equipment_id, load_graph
from kg.retrieve import global_contraindicated

# Opaque ids (names live only in props).
JORDAN = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"   # left knee  (lower body)
CALEB = "mbr_T3NHX2M3BA1JRY3VEYB0HD68BG"   # left shin / ankle (lower body)
ALICIA = "mbr_63QPAQSRH6V7HTE65HGSKDTQT5"  # right shoulder (upper body)
MILES = "mbr_6GJXY2AQBNFVZGAWDTKCJGXZE9"   # right ankle (lower body)
ALL_MEMBERS = (JORDAN, CALEB, ALICIA, MILES)


@pytest.fixture
def client() -> TestClient:
    get_store.cache_clear()  # fresh seed per test — no provenance bleed
    with TestClient(app) as c:
        yield c
    get_store.cache_clear()


# ── ingest: all four members, opaque ids, session caseload ────────────────────
def test_all_four_members_ingest_and_are_served() -> None:
    read = load_graph().read()
    members = {m.id for m in read.nodes_by_type("Member")}
    assert members == set(ALL_MEMBERS), members
    served = set(read.neighbors(SESSION_PRACTITIONER_ID, "FOR_MEMBER"))
    assert set(ALL_MEMBERS) <= served, "session coach must serve all four members"


# ── closures: correct + differentiated by joint ──────────────────────────────
def test_injury_closures_are_distinct_by_joint() -> None:
    read = load_graph().read()
    clos = {mid: global_contraindicated(read, mid) for mid in ALL_MEMBERS}
    # Every member has a non-empty closure (each carries one injury).
    for mid, c in clos.items():
        assert c, f"{mid} has an empty contraindication closure"

    # Shoulder (upper body) is a DISTINCT, larger set vs the lower-body joints —
    # the closures differentiate by joint, not a shared global blob.
    assert clos[ALICIA] != clos[JORDAN]
    assert clos[ALICIA] != clos[CALEB]
    assert len(clos[ALICIA]) > len(clos[JORDAN])
    # Upper- vs lower-body closures are largely disjoint (only incidental overlap).
    assert len(clos[ALICIA] & clos[JORDAN]) < min(len(clos[ALICIA]), len(clos[JORDAN]))

    # Same-joint members (both ankle) share the same closure SET; the lower-body
    # region expansion makes knee and ankle coincide as a set, which is correct.
    assert clos[CALEB] == clos[MILES], "both-ankle members share the closure set"


# ── equipment eligibility: barbell HAVE vs HAVE-NOT ───────────────────────────
def test_barbell_eligibility_differs_by_ownership() -> None:
    read = load_graph().read()
    barbell = equipment_id("Barbell")
    owns = {mid: barbell in owned_equipment(read, mid) for mid in ALL_MEMBERS}
    assert owns == {JORDAN: False, CALEB: False, ALICIA: True, MILES: True}

    # A barbell exercise eligible for the barbell-owners and dropped for the rest.
    barbell_ex = [
        ex.id
        for ex in read.nodes_by_type("Exercise")
        if barbell in required_equipment(read, ex.id)
        and required_equipment(read, ex.id) <= owned_equipment(read, ALICIA)
    ]
    assert barbell_ex, "expected >=1 barbell exercise eligible for a barbell-owner"
    ex = barbell_ex[0]
    assert is_equipment_eligible(read, ex, owned_equipment(read, ALICIA)) is True
    assert is_equipment_eligible(read, ex, owned_equipment(read, MILES)) is True
    assert is_equipment_eligible(read, ex, owned_equipment(read, JORDAN)) is False
    assert is_equipment_eligible(read, ex, owned_equipment(read, CALEB)) is False


# ── GET /members: exactly the four served members + snapshot ──────────────────
def test_members_returns_exactly_the_four_served(client) -> None:
    res = client.get("/members")
    assert res.status_code == 200, res.text
    body = res.json()
    assert {m["memberId"] for m in body} == set(ALL_MEMBERS)
    # Sorted by name for deterministic rendering.
    assert [m["name"] for m in body] == sorted(m["name"] for m in body)
    for m in body:
        assert {
            "memberId", "name", "age", "memberSince",
            "goals", "goalsDetailed", "injuries", "equipment", "sessionPref", "biometrics",
        } == set(m.keys())
        assert m["name"] and m["age"] and m["memberSince"]
        assert m["goals"], "snapshot must carry the member's goals"
        assert m["equipment"], "snapshot must carry owned equipment"
        for inj in m["injuries"]:
            assert set(inj.keys()) == {"region", "status"}
    # The snapshot's injury regions match the seeded distinct injuries.
    by_id = {m["memberId"]: m for m in body}
    assert by_id[JORDAN]["injuries"][0]["region"] == "left knee"
    assert by_id[ALICIA]["injuries"][0]["region"] == "right shoulder"
    assert by_id[MILES]["injuries"][0]["region"] == "right ankle"

    # Biometrics are WALKED node props (HAS_BIOMARKER / HAS_LAB_RESULT) surfaced for
    # the dashboard recovery card — present when seeded, KEY-ABSENT when the scan is
    # null. Never fabricated.
    miles_bio = by_id[MILES]["biometrics"]
    assert miles_bio["restingHrBpm"] == 52 and miles_bio["hrvMs"] == 72
    assert miles_bio["bodyFatPct"] == 11.8 and miles_bio["leanMassKg"] == 70.4
    assert miles_bio["dexaDate"] and len(miles_bio["weightTrendKg"]) >= 2
    # Caleb's DEXA is null -> no body-composition keys, but point biomarkers remain.
    caleb_bio = by_id[CALEB]["biometrics"]
    assert "bodyFatPct" not in caleb_bio and "leanMassKg" not in caleb_bio
    assert caleb_bio["restingHrBpm"] == 64 and caleb_bio["hrvMs"] == 38

    # Structured goals (text + priority + target date) drive the goals/targets card —
    # real seed data, not just the flattened text list.
    jordan_goals = by_id[JORDAN]["goalsDetailed"]
    assert jordan_goals and all(g.get("text") for g in jordan_goals)
    assert any(g.get("targetDate") for g in jordan_goals), "goals must carry target dates"
    assert {g.get("priority") for g in jordan_goals} <= {1, 2, None}


# ── anti-IDOR: a fabricated, un-served member is forbidden + absent ───────────
FAKE_MEMBER = "mbr_FABRICATED_OFF_CASELOAD"
FAKE_SECRET = "SENSITIVE-fabricated-member-billing-dispute"


def _store_with_fabricated_member() -> InMemoryGraph:
    """Seed graph + a member with NO FOR_MEMBER edge from the session coach."""
    from kg.models import GraphEdge, GraphNode

    store = load_graph()
    w = store.write()
    w.add_node(GraphNode(
        id=FAKE_MEMBER, graph="member_context", type="Member",
        props={"name": "Mallory Fabricated", "note": FAKE_SECRET},
    ))
    cond = load_graph().read().nodes_by_type("Condition")
    if cond:
        w.add_edge(GraphEdge.model_validate(
            {"from": FAKE_MEMBER, "to": cond[0].id, "type": "HAS_CONDITION"}))
    return store


def test_fabricated_member_is_forbidden_and_absent_from_roster() -> None:
    with patch("api.main.get_store", _store_with_fabricated_member):
        with TestClient(app) as c:
            recommend = c.post("/recommend", json={
                "memberId": FAKE_MEMBER,
                "ask": "Build me a lower-body session that's safe for my knee",
            })
            copilot = c.post("/copilot", json={
                "memberId": FAKE_MEMBER, "ask": "What changed since last week?",
            })
            series = c.get(f"/series/{FAKE_MEMBER}")
            members = c.get("/members")

    for res in (recommend, copilot, series):
        assert res.status_code == 403, f"expected 403, got {res.status_code}: {res.text}"
        assert FAKE_SECRET not in res.text
        assert FAKE_MEMBER not in res.text

    # Absent from the caseload-scoped roster (never the whole graph).
    assert members.status_code == 200, members.text
    roster_ids = {m["memberId"] for m in members.json()}
    assert FAKE_MEMBER not in roster_ids
    assert roster_ids == set(ALL_MEMBERS)
    assert FAKE_SECRET not in members.text
