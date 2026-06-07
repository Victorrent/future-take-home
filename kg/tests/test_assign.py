"""POST /assign — the coach's finalize action (A2-R26).

Hermetic: drives the in-memory seed graph via the TestClient (no Neo4j/LLM/net).
Asserts the differentiated invariant: the server RE-ASSERTS the deterministic
safety closure on assign, so a finalized plan can NEVER carry a contraindicated
exercise — even when the client submits one. Off-caseload assign is 403.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import app, get_store
from kg.retrieve import global_contraindicated

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera (seed), left-knee injury


@pytest.fixture
def client() -> TestClient:
    get_store.cache_clear()
    with TestClient(app) as c:
        yield c
    get_store.cache_clear()


def _safe_exercise_id(client: TestClient) -> str:
    """A surfaced (closure-passing) exercise id for the seed member."""
    # A graph-grounded ask that surfaces safe exercises for the knee-injured seed
    # member. NOTE: a lower-body "safe for my knee" ask is correctly thin now — every
    # lower-body graph candidate is contraindicated, so it degrades to manual review
    # (see the Hybrid grounding policy) and surfaces no exercises to pick from.
    res = client.post(
        "/recommend",
        json={
            "memberId": SEED_MEMBER,
            "ask": "upper body push and pull session",
            "timeWindowMin": 50,
        },
    )
    assert res.status_code == 200, res.text
    return res.json()["exercises"][0]["exerciseId"]


def test_assign_reasserts_safety_closure_and_persists(client):
    contraindicated = sorted(global_contraindicated(get_store().read(), SEED_MEMBER))
    assert contraindicated, "seed member must have a non-empty contraindication closure"
    bad = contraindicated[0]
    good = _safe_exercise_id(client)
    assert good not in contraindicated

    res = client.post(
        "/assign",
        json={
            "memberId": SEED_MEMBER,
            "title": "Mon · lower body",
            "exercises": [
                {"exerciseId": good, "name": "Safe lift", "phase": "main"},
                {"exerciseId": bad, "name": "Contraindicated lift", "phase": "main"},
            ],
        },
    )
    assert res.status_code == 200, res.text
    plan = res.json()

    # SAFETY RE-ASSERTION: the contraindicated submission is dropped, the safe one kept.
    kept_ids = {e["exerciseId"] for e in plan["exercises"]}
    assert good in kept_ids
    assert bad not in kept_ids
    assert bad in plan["droppedForSafety"]
    assert plan["planId"].startswith("plan_")
    assert plan["memberId"] == SEED_MEMBER

    # Persisted to the graph: Member -HAS_ASSIGNED_PLAN-> plan -INCLUDES_EXERCISE-> kept ONLY.
    read = get_store().read()
    assert plan["planId"] in read.neighbors(SEED_MEMBER, "HAS_ASSIGNED_PLAN")
    included = set(read.neighbors(plan["planId"], "INCLUDES_EXERCISE"))
    assert good in included
    assert bad not in included, (
        "a contraindicated exercise persisted into an assigned plan — closure bypassed"
    )


def test_assign_off_caseload_member_is_forbidden(client):
    res = client.post(
        "/assign",
        json={
            "memberId": "mbr_NOT_ON_CASELOAD",
            "exercises": [{"exerciseId": "x", "name": "X"}],
        },
    )
    assert res.status_code == 403, res.text
    assert "forbidden" in res.json()["detail"]
