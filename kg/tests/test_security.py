"""HIPAA control tests (ADR): security headers / CSP, the PHI-access audit trail,
fail-closed edge authn, and the Neo4j secrets-from-env contract."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import app
from kg import audit as audit_mod
from kg.auth import serves
from kg.graph_store_neo4j import Neo4jGraph
from kg.ingest import load_graph


def test_security_headers_present():
    with TestClient(app) as c:
        r = c.get("/health")
    assert r.status_code == 200
    csp = r.headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "fonts.googleapis.com" not in csp  # no third-party origin
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "DENY"


def test_audit_records_allow_and_deny():
    sink = audit_mod.CapturingAuditSink()
    audit_mod.set_sink(sink)
    try:
        with TestClient(app) as c:
            roster = c.get("/members").json()
            assert roster, "seed caseload should be non-empty"
            member_id = roster[0]["memberId"]
            c.post("/recommend", json={"memberId": member_id, "ask": "lower body"})
            c.post("/recommend", json={"memberId": "mbr_off_caseload", "ask": "x"})
    finally:
        audit_mod.set_sink(audit_mod.LoggingAuditSink())

    actions = [(e.action, e.outcome, e.member_id) for e in sink.events]
    assert ("members", "allowed", None) in actions
    assert ("recommend", "allowed", member_id) in actions
    assert ("recommend", "forbidden", "mbr_off_caseload") in actions
    # No PHI beyond opaque ids — the record has only ids/action/outcome/ts.
    expected = {"ts", "practitioner_id", "role_id", "action", "member_id", "outcome"}
    assert all(set(vars(e)) == expected for e in sink.events)


def test_serves_fails_closed_for_unbound_principal():
    """`serves` denies an unbound (None/empty) principal — no implicit-trust path.
    A bound coach is admitted only for a member on their FOR_MEMBER caseload."""
    read = load_graph().read()
    coach = "prac_coach_01j8f3kh2np8r0vwxy3z4q"
    served = read.neighbors(coach, "FOR_MEMBER")
    assert served, "seed coach must have a caseload"
    member = served[0]

    assert serves(read, None, member) is False, "None principal must be denied (fail closed)"
    assert serves(read, "", member) is False, "empty principal must be denied"
    assert serves(read, coach, member) is True, "bound coach serves their caseload member"
    assert serves(read, coach, "mbr_not_on_caseload") is False, "off-caseload denied"


def test_auth_fail_closed_when_dev_disabled_and_no_oidc(monkeypatch):
    monkeypatch.setenv("KG_DEV_AUTH", "0")  # disable mock auth (no IdP configured)
    monkeypatch.delenv("KG_OIDC_JWKS_URL", raising=False)
    with TestClient(app) as c:
        r = c.get("/members")
    assert r.status_code == 401


def test_neo4j_from_env_fail_closed(monkeypatch):
    for key in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD", "NEO4J_DATABASE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("KG_REQUIRE_TLS", raising=False)

    with pytest.raises(RuntimeError):  # missing secrets
        Neo4jGraph.from_env()

    monkeypatch.setenv("NEO4J_URI", "bolt://neo4j:7687")  # plaintext
    monkeypatch.setenv("NEO4J_USER", "neo4j")
    monkeypatch.setenv("NEO4J_PASSWORD", "x")
    with pytest.raises(RuntimeError):  # TLS required
        Neo4jGraph.from_env()

    monkeypatch.setenv("NEO4J_URI", "neo4j+s://neo4j:7687")  # TLS ok
    graph = Neo4jGraph.from_env()
    graph.close()
