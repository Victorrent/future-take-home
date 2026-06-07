"""FastAPI TestClient over the in-memory pipeline (A2-R6/R7/R8).

Hermetic: the API is driven entirely over the in-memory seed graph
(`kg.ingest.load_graph` via `api.main.get_store`) with the DETERMINISTIC stub
generator on the request path — NO live Neo4j, NO LLM, NO network. The
`graph_store_neo4j` adapter exists for the docker run and is NOT exercised here.

Asserts the API contract:
  1. POST /recommend for the seed member + a knee-relevant ask returns 200.
  2. The response is the FROZEN-SEAM RecommendationResponse shape (structured
     workout phases, scored exercises, structured explanation trace).
  3. Provenance is present (filteredOut entries with GraphPaths AND graph-backed
     explanation claims).
  4. SAFETY RE-ASSERTION: NO contraindicated exercise id appears ANYWHERE in the
     response — the API must not leak past the deterministic closure.
  5. The structured explanation serializes per the seam (GraphEdge.source under
     the JSON alias "from"), so the API never reshapes the field by hand.
  6. The degrade path returns 200 with an honest manual-review response (nothing
     fabricated) for a thin-context member.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import SESSION_PRACTITIONER_ID, app, get_store
from kg.graph_store import InMemoryGraph
from kg.ingest import load_graph
from kg.models import GraphEdge, GraphNode
from kg.retrieve import global_contraindicated

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera (seed), left-knee injury


@pytest.fixture
def client() -> TestClient:
    # Hermetic: rebuild the in-memory seed graph fresh for each test so prior
    # provenance writes don't bleed across cases.
    get_store.cache_clear()
    with TestClient(app) as c:
        yield c
    get_store.cache_clear()


def _all_exercise_ids(resp: dict) -> set[str]:
    """Every exercise id surfaced anywhere in the response payload."""
    ids: set[str] = set()
    for block in resp.get("workout") or []:
        for ex in block.get("exercises") or []:
            ids.add(ex["exerciseId"])
    for ex in resp.get("exercises") or []:
        ids.add(ex["exerciseId"])
    return ids


# ── 1·2·3·4·5 — happy path: graph-grounded ask, no contraindicated id leaks ───
def test_recommend_seed_member_is_structured_and_leaks_no_contraindication(client):
    contraindicated = global_contraindicated(get_store().read(), SEED_MEMBER)
    assert contraindicated, "seed member must have a non-empty contraindication closure"

    res = client.post(
        "/recommend",
        json={
            # Graph-grounded ask: upper-body patterns survive Jordan's knee closure,
            # so the slice carries real graph candidates (not vector-only). Her knee
            # closure is non-empty regardless, so the no-leak assertions still bite.
            "memberId": SEED_MEMBER,
            "ask": "upper body push and pull session",
            "timeWindowMin": 50,
        },
    )
    # 1 · 200.
    assert res.status_code == 200, res.text
    body = res.json()

    # 2 · Structured seam shape: a real workout with phases + scored exercises.
    assert body["recommendation"] != "synthesis unavailable — manual review"
    assert body["workout"], "happy path must synthesize a workout"
    phases = {b["phase"] for b in body["workout"]}
    assert "main" in phases
    assert phases <= {"warmup", "main", "cooldown"}
    assert body["exercises"], "selected exercises must be present"
    for ex in body["exercises"]:
        assert {"exerciseId", "name", "score", "via"} <= ex.keys()
        assert ex["via"] in {"graph", "vector", "both"}

    # 4 · SAFETY: NO contraindicated id anywhere in the response.
    surfaced = _all_exercise_ids(body)
    assert surfaced, "expected at least one surfaced exercise"
    assert surfaced.isdisjoint(contraindicated), (
        "a contraindicated exercise leaked through the API — closure bypassed"
    )
    # Slice-level removed set equals the closure (retrieval reused it).
    assert set(body["safety"]["removedExerciseIds"]) == contraindicated
    assert body["safety"]["passed"] is True
    assert body["safety"]["thinContext"] is False

    # 3 · Provenance present: filteredOut entries carry GraphPaths AND the
    # explanation is a structured, graph-backed trace.
    assert body["filteredOut"], "filteredOut provenance must be present"
    assert {f["exerciseId"] for f in body["filteredOut"]} == contraindicated
    for f in body["filteredOut"]:
        assert "path" in f and "summary" in f["path"]

    explanation = body["explanation"]
    assert isinstance(explanation, dict) and "claims" in explanation
    assert explanation["claims"], "structured explanation must carry claims"
    for claim in explanation["claims"]:
        assert isinstance(claim["text"], str) and claim["text"]
        path = claim["supportedBy"]
        # A2-R5 invariant: every claim traces to a NON-EMPTY path.
        assert path["nodes"] and path["edges"], "claim must trace to a real edge"
        # 5 · GraphEdge serializes its source under the alias "from".
        for edge in path["edges"]:
            assert "from" in edge and "to" in edge and "type" in edge
            assert "from_" not in edge

    # runId persisted.
    assert body["runId"], "response must carry the persisted runId"


# ── 6 — degrade path: authorized thin-context member fabricates nothing ───────
THIN_MEMBER = "mbr_AUTHORIZED_THIN"


def _store_with_authorized_thin_member() -> InMemoryGraph:
    """Seed graph + a sparse member on the session coach's caseload.

    Unknown/off-caseload members now correctly 403 before retrieval. This fixture
    keeps the thin-context/no-fabrication oracle meaningful under anti-IDOR by
    authorizing a member that has no conditions or usable grounding.
    """
    store = load_graph()
    w = store.write()
    w.add_node(
        GraphNode(
            id=THIN_MEMBER,
            graph="member_context",
            type="Member",
            props={"name": "Thin Context Member"},
        )
    )
    w.add_edge(
        GraphEdge.model_validate(
            {"from": SESSION_PRACTITIONER_ID, "to": THIN_MEMBER, "type": "FOR_MEMBER"}
        )
    )
    return store


def test_recommend_thin_context_degrades_without_fabricating(client):
    from unittest.mock import patch

    with patch("api.main.get_store", _store_with_authorized_thin_member):
        res = client.post(
            "/recommend",
            json={
                "memberId": THIN_MEMBER,
                "ask": "zzzqxw nonsense token unmatched gibberish",
            },
        )
    assert res.status_code == 200, res.text
    body = res.json()

    assert body["safety"]["thinContext"] is True
    assert body["recommendation"] == "synthesis unavailable — manual review"
    assert body["workout"] == [], "degrade must NOT fabricate a workout"
    assert body["exercises"] == []
    # Defensive-render contract: explanation is still the structured shape
    # (possibly empty claims) — the UI treats empty claims as "no graph-backed
    # explanation available".
    assert isinstance(body["explanation"], dict)
    assert "claims" in body["explanation"]
    assert body["runId"], "a degraded run is still persisted for auditability"


# ── 7 — anti-IDOR: practitioner/role are server-bound, not accepted from body ──
def test_recommend_rejects_client_supplied_practitioner_and_role(client):
    # RecommendationRequest is extra="forbid": an attempt to smuggle session
    # principals (practitionerId/roleId) in the body is REJECTED at the edge (422,
    # the strongest anti-IDOR posture) — never silently ignored, never reaching the
    # pipeline. The attacker ids appear only in the field-error locator, never as
    # accepted values.
    res = client.post(
        "/recommend",
        json={
            "memberId": SEED_MEMBER,
            "ask": "Build me a lower-body session that's safe for my knee",
            "practitionerId": "prac_ATTACKER",
            "roleId": "role_ADMIN",
        },
    )
    assert res.status_code == 422, res.text
    forbidden = {
        tuple(e["loc"]) for e in res.json()["detail"] if e["type"] == "extra_forbidden"
    }
    assert ("body", "practitionerId") in forbidden
    assert ("body", "roleId") in forbidden


# ── 8 — anti-IDOR: /recommend authorizes the body memberId against the caller ──
# (mirrors /copilot) — a pull for a member OFF the server-bound coach's caseload
# is FORBIDDEN (403) and leaks ZERO victim data.
VICTIM_MEMBER = "mbr_RECOMMEND_VICTIM"
VICTIM_SECRET = "SENSITIVE-knee-injury-billing-dispute"


def _store_with_recommend_victim() -> InMemoryGraph:
    """Seed graph + a SECOND member the session coach does NOT serve.

    The victim has a left-knee condition (so the pipeline WOULD synthesize a real
    plan for them) but NO FOR_MEMBER edge from the session coach — an authorized
    /recommend must refuse the victim before any context is walked.
    """
    store = load_graph()
    w = store.write()
    w.add_node(GraphNode(
        id=VICTIM_MEMBER, graph="member_context", type="Member",
        props={"name": "Pat Victim", "note": VICTIM_SECRET},
    ))
    # Mirror the seed member's knee condition so retrieval is non-thin for them.
    cond = load_graph().read().nodes_by_type("Condition")
    if cond:
        w.add_edge(GraphEdge.model_validate(
            {"from": VICTIM_MEMBER, "to": cond[0].id, "type": "HAS_CONDITION"}))
    return store


def test_recommend_blocks_cross_member_idor(client):
    """RED-FIRST: one server-bound coach (serves SEED_MEMBER) must NOT pull a
    DIFFERENT member's plan just by swapping the body memberId. Served -> 200;
    un-served victim -> 403 with a GENERIC body and ZERO victim data."""
    from unittest.mock import patch

    with patch("api.main.get_store", _store_with_recommend_victim):
        with TestClient(app) as c:
            served = c.post("/recommend", json={
                "memberId": SEED_MEMBER,
                "ask": "Build me a lower-body session that's safe for my knee",
            })
            assert served.status_code == 200, served.text

            victim = c.post("/recommend", json={
                "memberId": VICTIM_MEMBER,
                "ask": "Build me a lower-body session that's safe for my knee",
            })
            assert victim.status_code == 403, (
                f"cross-member /recommend must be FORBIDDEN, got "
                f"{victim.status_code}: {victim.text}"
            )
            # Generic body — zero victim data, no workout, no member id echoed.
            assert VICTIM_SECRET not in victim.text
            assert VICTIM_MEMBER not in victim.text
            assert "workout" not in victim.json()


# ── 9 — v1.2: /recommend now carries the three deterministic tracks ───────────
def test_recommend_returns_three_tracks_one_recommended(client):
    res = client.post(
        "/recommend",
        # Graph-grounded ask (upper-body patterns survive Jordan's knee closure) so
        # a real banded plan synthesizes; a knee-SAFE lower-body ask is vector-only
        # for Jordan and correctly degrades (covered in the grounding tests).
        json={"memberId": SEED_MEMBER, "ask": "upper body push and pull session"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    tracks = body.get("tracks")
    assert tracks and {t["id"] for t in tracks} == {"deload", "standard", "progress"}
    recommended = [t for t in tracks if t["recommended"]]
    assert len(recommended) == 1, "exactly one recommended track"
    assert recommended[0]["id"] == "deload", "Jordan -> De-load by the graph-default rule"

    contraindicated = global_contraindicated(get_store().read(), SEED_MEMBER)
    for t in tracks:
        placed = {ex["exerciseId"] for b in t["workout"] for ex in b["exercises"]}
        assert placed.isdisjoint(contraindicated), f"track {t['id']} leaked a contraindicated id"
        assert set(t["safety"]["removedExerciseIds"]) == contraindicated
    # Back-compat: top-level workout mirrors the recommended track.
    rec_workout = recommended[0]["workout"]
    assert body["workout"] == rec_workout


# ── 10 — v1.2: GET /exercise/{id}/graph — nodes+edges, off-caseload 403 ───────
EG_VICTIM = "mbr_EXGRAPH_VICTIM"


def _store_with_exgraph_victim() -> InMemoryGraph:
    """Seed graph + a member the session coach does NOT serve (no FOR_MEMBER)."""
    store = load_graph()
    w = store.write()
    w.add_node(GraphNode(
        id=EG_VICTIM, graph="member_context", type="Member", props={"name": "Off Caseload"},
    ))
    return store


def test_exercise_graph_returns_nodes_and_edges_for_served_member(client):
    g = get_store().read()
    exercise = g.nodes_by_type("Exercise")[0]
    res = client.get(f"/exercise/{exercise.id}/graph", params={"memberId": SEED_MEMBER})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["exerciseId"] == exercise.id
    assert len(body["nodes"]) >= 2 and body["edges"]
    # Each node carries the member-contextual contraindicated flag.
    for n in body["nodes"]:
        assert {"id", "label", "type", "contraindicated"} <= n.keys()
        assert isinstance(n["contraindicated"], bool)
    # Edges serialize source under the seam alias "from".
    for e in body["edges"]:
        assert "from" in e and "to" in e and "type" in e and "from_" not in e


def test_exercise_graph_forbids_off_caseload_member(client):
    from unittest.mock import patch

    with patch("api.main.get_store", _store_with_exgraph_victim):
        with TestClient(app) as c:
            exercise = load_graph().read().nodes_by_type("Exercise")[0]
            res = c.get(f"/exercise/{exercise.id}/graph", params={"memberId": EG_VICTIM})
            assert res.status_code == 403, res.text
            assert EG_VICTIM not in res.text  # generic body, zero leak


def test_exercise_graph_unknown_exercise_404(client):
    res = client.get("/exercise/ex_DOES_NOT_EXIST/graph", params={"memberId": SEED_MEMBER})
    assert res.status_code == 404, res.text
