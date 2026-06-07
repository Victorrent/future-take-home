"""Manual coach swap: graph-grounded alternatives() + the /exercise/{id}/alternatives
surface (v1.2).

The picker offers SAME-pattern, equipment-eligible, injury-safe swap candidates for
ONE exercise viewed for ONE member — the manual sibling of substitute(). These tests
pin the deterministic candidate set, the filter-before-cap order, anti-IDOR/404/422/401
on the endpoint, and the end-to-end safety spine: equipment eligibility is enforced at
SELECTION time (the alternatives endpoint), while the contraindication closure is the
ONLY assign-time wall — so a swap of unowned-gear gear persists, a contraindicated swap
never does.

Hermetic: drives the in-memory seed graph via the TestClient (no Neo4j/LLM/net).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import app, get_store
from kg.equipment import alternatives, is_equipment_eligible, owned_equipment
from kg.graph_store import InMemoryGraph
from kg.models import GraphNode
from kg.retrieve import global_contraindicated

SEED = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera (dumbbell/kb/mat/band/bench, NO barbell)
# Barbell Decline Bench Press — not contraindicated, requires barbell (Jordan lacks
# it, so the original itself is ineligible; alternatives() never gates on that), 2
# eligible-safe same-pattern peers.
ORIGIN_BARBELL = "0b3178cf-bf89-45a3-bfb0-27310ef6ef38"
# Kneeling Stability Ball Lat Stretch — IS contraindicated, has a pattern, 2 siblings.
ORIGIN_CONTRA = "12918da8-e735-45e3-9185-8f6c074397a3"


@pytest.fixture
def client() -> TestClient:
    get_store.cache_clear()
    with TestClient(app) as c:
        yield c
    get_store.cache_clear()


def _ctx():
    g = get_store().read()
    return g, owned_equipment(g, SEED), global_contraindicated(g, SEED)


# ── unit: alternatives() ──────────────────────────────────────────────────────
def test_alternatives_are_same_pattern_eligible_and_safe(client):
    g, avail, contra = _ctx()
    result = alternatives(g, ORIGIN_BARBELL, avail, contra)
    assert len(result) >= 1, "fixture must yield >=1 eligible-safe same-pattern peer"
    origin_pats = {e.to for e in g.out_edges(ORIGIN_BARBELL, "USES_PATTERN")}
    for alt in result:
        alt_pats = {e.to for e in g.out_edges(alt.exerciseId, "USES_PATTERN")}
        assert origin_pats & alt_pats, "alternative must share a movement pattern"
        assert is_equipment_eligible(g, alt.exerciseId, avail)
        assert alt.exerciseId not in contra
        assert alt.exerciseId != ORIGIN_BARBELL
        assert len(alt.path.edges) == 2, "path proves both USES_PATTERN edges to the shared node"


def test_no_movement_pattern_returns_empty():
    g = InMemoryGraph()
    g.write().add_node(
        GraphNode(id="ex_lonely", graph="movement_clinical", type="Exercise",
                  props={"name": "Lonely Exercise"})
    )
    read = g.read()
    assert alternatives(read, "ex_lonely", set(), set()) == []


def test_respects_exclude_preserves_count(client):
    g, avail, contra = _ctx()
    full = alternatives(g, ORIGIN_BARBELL, avail, contra)
    assert len(full) >= 2, "exclude test needs >=2 peers to prove filter-before-cap"
    top = full[0].exerciseId
    pruned = alternatives(g, ORIGIN_BARBELL, avail, contra, exclude=frozenset({top}))
    pruned_ids = {a.exerciseId for a in pruned}
    assert top not in pruned_ids
    assert {a.exerciseId for a in full[1:]} <= pruned_ids


def test_deterministic_order(client):
    g, avail, contra = _ctx()
    a = [x.exerciseId for x in alternatives(g, ORIGIN_BARBELL, avail, contra)]
    b = [x.exerciseId for x in alternatives(g, ORIGIN_BARBELL, avail, contra)]
    assert a == b, "two calls must return byte-identical ordered ids"
    origin_pats = {e.to for e in g.out_edges(ORIGIN_BARBELL, "USES_PATTERN")}
    shared = [
        len(origin_pats & {e.to for e in g.out_edges(i, "USES_PATTERN")}) for i in a
    ]
    assert shared == sorted(shared, reverse=True), "more shared patterns rank first"


def test_contraindicated_origin_still_yields_safe_siblings(client):
    g, avail, contra = _ctx()
    assert ORIGIN_CONTRA in contra, "fixture: origin must itself be contraindicated"
    result = alternatives(g, ORIGIN_CONTRA, avail, contra)
    assert len(result) >= 1
    origin_pats = {e.to for e in g.out_edges(ORIGIN_CONTRA, "USES_PATTERN")}
    for alt in result:
        assert alt.exerciseId not in contra
        assert alt.exerciseId != ORIGIN_CONTRA
        assert origin_pats & {e.to for e in g.out_edges(alt.exerciseId, "USES_PATTERN")}


# ── api ───────────────────────────────────────────────────────────────────────
def test_alternatives_200_happy(client):
    g, avail, contra = _ctx()
    res = client.get(f"/exercise/{ORIGIN_BARBELL}/alternatives?memberId={SEED}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["exerciseId"] == ORIGIN_BARBELL
    alts = body["alternatives"]
    assert len(alts) >= 1
    origin_pats = {e.to for e in g.out_edges(ORIGIN_BARBELL, "USES_PATTERN")}
    for alt in alts:
        assert is_equipment_eligible(g, alt["exerciseId"], avail)
        assert alt["exerciseId"] not in contra
        assert alt["exerciseId"] != ORIGIN_BARBELL
        assert origin_pats & {e.to for e in g.out_edges(alt["exerciseId"], "USES_PATTERN")}
        assert len(alt["path"]["edges"]) == 2
    # by_alias dump: GraphEdge.source serializes under the seam alias "from".
    assert "from" in alts[0]["path"]["edges"][0]
    assert "source" not in alts[0]["path"]["edges"][0]


def test_alternatives_403_off_caseload(client):
    res = client.get(f"/exercise/{ORIGIN_BARBELL}/alternatives?memberId=mbr_off_caseload")
    assert res.status_code == 403, res.text
    body = res.json()
    assert "forbidden" in body["detail"]
    # No PHI / no exercise or alternative ids leak on the denial.
    assert ORIGIN_BARBELL not in body["detail"]
    assert set(body.keys()) == {"detail"}


def test_alternatives_404_unknown_exercise(client):
    res = client.get(f"/exercise/not-a-real-id/alternatives?memberId={SEED}")
    assert res.status_code == 404, res.text


def test_alternatives_422_missing_memberId(client):
    res = client.get(f"/exercise/{ORIGIN_BARBELL}/alternatives")
    assert res.status_code == 422, res.text


def test_alternatives_401_unauthenticated(monkeypatch):
    monkeypatch.setenv("KG_DEV_AUTH", "0")
    monkeypatch.delenv("KG_OIDC_JWKS_URL", raising=False)
    get_store.cache_clear()
    with TestClient(app) as c:
        res = c.get(f"/exercise/{ORIGIN_BARBELL}/alternatives?memberId={SEED}")
    get_store.cache_clear()
    assert res.status_code == 401, res.text


# ── e2e safety: alternatives() candidate ⟶ /assign re-asserts the closure ──────
def test_swapped_alternative_persists(client):
    g, avail, contra = _ctx()
    alt = alternatives(g, ORIGIN_BARBELL, avail, contra)[0]
    res = client.post(
        "/assign",
        json={
            "memberId": SEED,
            "title": "swap test",
            "exercises": [{"exerciseId": alt.exerciseId, "name": alt.name, "phase": "main"}],
        },
    )
    assert res.status_code == 200, res.text
    plan = res.json()
    assert alt.exerciseId in {e["exerciseId"] for e in plan["exercises"]}
    assert alt.exerciseId not in plan["droppedForSafety"]


def test_contraindicated_swap_is_dropped_on_assign(client):
    contra = sorted(global_contraindicated(get_store().read(), SEED))
    assert contra, "seed member must have a non-empty contraindication closure"
    bad = contra[0]
    res = client.post(
        "/assign",
        json={
            "memberId": SEED,
            "exercises": [{"exerciseId": bad, "name": "Contraindicated swap", "phase": "main"}],
        },
    )
    assert res.status_code == 200, res.text
    plan = res.json()
    assert bad not in {e["exerciseId"] for e in plan["exercises"]}
    assert bad in plan["droppedForSafety"]


def test_unowned_equipment_swap_is_not_dropped_on_assign(client):
    # ORIGIN_BARBELL requires barbell (Jordan does NOT own it) and is NOT contraindicated.
    # /assign re-asserts ONLY the safety closure, never equipment — so it persists.
    # Equipment eligibility lives at SELECTION time (the alternatives endpoint).
    contra = global_contraindicated(get_store().read(), SEED)
    assert ORIGIN_BARBELL not in contra
    res = client.post(
        "/assign",
        json={
            "memberId": SEED,
            "exercises": [{"exerciseId": ORIGIN_BARBELL, "name": "Barbell lift", "phase": "main"}],
        },
    )
    assert res.status_code == 200, res.text
    plan = res.json()
    assert ORIGIN_BARBELL in {e["exerciseId"] for e in plan["exercises"]}
    assert ORIGIN_BARBELL not in plan["droppedForSafety"]
