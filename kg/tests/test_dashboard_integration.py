"""Coach-dashboard integration: copilot + charts ground against the REAL graph.

Hermetic — in-memory seed graph (`kg.ingest.load_graph` via `api.main.get_store`),
FastAPI `TestClient`, no live Neo4j / LLM / network. Proves the dashboard's
free-text copilot and the chart series read ONLY from walked node props:

  (a) /recommend stays injury-safe (plan disjoint from the closure; removed == closure).
  (b) /copilot grounds for the 3 quick prompts AND free-text asks (server-side
      intent routing, NO LLM) — thinContext False, every groundedIn path has a
      real edge.
  (c) an authorized member with NO longitudinal nodes goes thin and fabricates
      NO number (no digit in the answer).
  (d) /series returns the EXACT seed truth (every point a node prop).
  (e) cross-member (victim off-caseload) -> 403 on /recommend, /copilot AND
      /series, with the victim's secret never in any body.
"""

from __future__ import annotations

import re
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api.main import SESSION_PRACTITIONER_ID, app, get_store
from kg.graph_store import InMemoryGraph
from kg.ingest import load_graph
from kg.models import GraphEdge, GraphNode
from kg.retrieve import global_contraindicated

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera (seed), left-knee injury

# Ground truth for the seed member (data/member-context.json).
SEED_ADHERENCE_PCT = [100, 100, 75, 50]
SEED_SLEEP = [6.1, 5.4, 7.2, 6.0, 5.1, 7.8, 6.3]
SEED_ENGAGEMENT = [0, 0, 2, 1]

QUICK_PROMPT_IDS = ("morning_brief", "adherence_trend", "sleep_recovery")
FREE_TEXT_ASKS = (
    "How is sleep affecting recovery?",
    "What changed since last week?",
    "Churn risk",
    "What exercises were filtered and why?",
    "Is Jordan at risk of knee aggravation?",
)


@pytest.fixture
def client() -> TestClient:
    get_store.cache_clear()  # fresh seed per test — no provenance bleed
    with TestClient(app) as c:
        yield c
    get_store.cache_clear()


def _grounded_ok(answer: dict) -> None:
    """A grounded answer: thinContext False, >=1 path, each path >=1 node + >=1 edge."""
    assert answer["thinContext"] is False, answer["answer"]
    assert answer["groundedIn"], "grounded answer must carry >=1 path"
    for path in answer["groundedIn"]:
        assert path["nodes"], "every groundedIn path must have >=1 node"
        assert path["edges"], "every groundedIn path must have >=1 edge"


# ── (a) /recommend stays injury-safe ──────────────────────────────────────────
def test_recommend_plan_is_injury_safe_and_grounded(client):
    closure = global_contraindicated(get_store().read(), SEED_MEMBER)
    assert closure, "seed member must have a non-empty closure"

    res = client.post(
        "/recommend",
        json={
            # Graph-grounded ask: upper-body patterns survive Jordan's knee closure
            # so a real plan synthesizes; her closure is non-empty regardless, so
            # the no-leak assertions still bite.
            "memberId": SEED_MEMBER,
            "ask": "upper body push and pull session",
            "timeWindowMin": 50,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()

    phases = {b["phase"] for b in body["workout"]}
    assert {"warmup", "main", "cooldown"} == phases or (
        "main" in phases and phases <= {"warmup", "main", "cooldown"}
    )

    plan_ids = {
        ex["exerciseId"] for block in body["workout"] for ex in block["exercises"]
    }
    assert plan_ids, "happy path must synthesize a workout"
    assert plan_ids.isdisjoint(closure), "plan leaked a contraindicated exercise"
    assert set(body["safety"]["removedExerciseIds"]) == closure
    assert body["safety"]["thinContext"] is False


# ── (b) /copilot grounds for quick prompts AND free text ──────────────────────
@pytest.mark.parametrize("prompt_id", QUICK_PROMPT_IDS)
def test_copilot_quick_prompts_ground(client, prompt_id):
    res = client.post("/copilot", json={"memberId": SEED_MEMBER, "quickPromptId": prompt_id})
    assert res.status_code == 200, res.text
    _grounded_ok(res.json())


@pytest.mark.parametrize("ask", FREE_TEXT_ASKS)
def test_copilot_free_text_grounds(client, ask):
    res = client.post("/copilot", json={"memberId": SEED_MEMBER, "ask": ask})
    assert res.status_code == 200, res.text
    _grounded_ok(res.json())


# ── (c) authorized member with NO longitudinal nodes -> thin, no fabricated number
THIN_MEMBER = "mbr_DASH_THIN"


def _store_with_authorized_thin_member() -> InMemoryGraph:
    """Seed graph + a bare member on the session coach's caseload (no conditions,
    no adherence/sleep/sessions). Grounded handlers must go thin, never fabricate."""
    store = load_graph()
    w = store.write()
    w.add_node(GraphNode(
        id=THIN_MEMBER, graph="member_context", type="Member",
        props={"name": "Thin Dash Member"},
    ))
    w.add_edge(GraphEdge.model_validate(
        {"from": SESSION_PRACTITIONER_ID, "to": THIN_MEMBER, "type": "FOR_MEMBER"}))
    return store


def test_copilot_thin_member_states_limit_without_a_number(client):
    with patch("api.main.get_store", _store_with_authorized_thin_member):
        res = client.post(
            "/copilot",
            json={"memberId": THIN_MEMBER, "ask": "Is the member at risk of knee aggravation?"},
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["thinContext"] is True
    assert body["groundedIn"] == []
    assert not re.search(r"\d", body["answer"]), (
        f"thin answer must carry NO fabricated number: {body['answer']!r}"
    )


# ── (d) /series returns the EXACT seed truth ──────────────────────────────────
def test_series_returns_exact_seed_truth(client):
    res = client.get(f"/series/{SEED_MEMBER}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["memberId"] == SEED_MEMBER
    assert [p["pct"] for p in body["adherence"]] == SEED_ADHERENCE_PCT
    assert body["sleep"] == SEED_SLEEP
    assert [e["completed"] for e in body["engagement"]] == SEED_ENGAGEMENT


# ── (e) cross-member: victim off-caseload -> 403 everywhere, secret never leaks ─
VICTIM_MEMBER = "mbr_DASH_VICTIM"
VICTIM_SECRET = "SENSITIVE-dashboard-injury-billing-dispute"


def _store_with_victim() -> InMemoryGraph:
    """Seed graph + a SECOND member the session coach does NOT serve (no
    FOR_MEMBER edge). Has a knee condition so a plan WOULD synthesize for them."""
    store = load_graph()
    w = store.write()
    w.add_node(GraphNode(
        id=VICTIM_MEMBER, graph="member_context", type="Member",
        props={"name": "Pat Victim", "note": VICTIM_SECRET},
    ))
    cond = load_graph().read().nodes_by_type("Condition")
    if cond:
        w.add_edge(GraphEdge.model_validate(
            {"from": VICTIM_MEMBER, "to": cond[0].id, "type": "HAS_CONDITION"}))
    return store


def test_cross_member_is_forbidden_on_every_surface():
    with patch("api.main.get_store", _store_with_victim):
        with TestClient(app) as c:
            recommend = c.post("/recommend", json={
                "memberId": VICTIM_MEMBER,
                "ask": "Build me a lower-body session that's safe for my knee",
            })
            copilot = c.post("/copilot", json={
                "memberId": VICTIM_MEMBER, "ask": "What changed since last week?",
            })
            series = c.get(f"/series/{VICTIM_MEMBER}")

    for res in (recommend, copilot, series):
        assert res.status_code == 403, f"expected 403, got {res.status_code}: {res.text}"
        assert VICTIM_SECRET not in res.text
        assert VICTIM_MEMBER not in res.text
