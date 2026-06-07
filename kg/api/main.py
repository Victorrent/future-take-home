"""FastAPI surface over the deterministic KG recommendation pipeline (A2-R6/R7/R8).

ONE endpoint — POST /recommend — runs the `kg.runtime` LangGraph pipeline over an
in-memory graph (`kg.ingest.load_graph`) and returns the FROZEN-SEAM
`RecommendationResponse` (Pydantic, mirrors a2-wireframe.ts).

Serialization contract (do NOT hardcode the explanation field's shape here):
  * The response is emitted via `RecommendationResponse.model_dump(by_alias=True)`
    — GENERIC. `explanation` is whatever the Pydantic model produces (a nested
    ExplanationTrace `{claims:[{text, supportedBy:{nodes,edges,summary}}]}`); the
    API never reshapes it. A future seam change flows through untouched.
  * `by_alias=True` so GraphEdge.source serializes under its JSON alias "from"
    (the seam: `{"from":..., "to":..., "type":..., "props":...}`).

Anti-IDOR (A2-R25): `practitionerId` / `roleId` are SERVER-BOUND from the session,
NEVER from the client/LLM. `memberId` is likewise server-bound in production
(derived from the authenticated principal). For the v1 demo there is no auth
layer, so memberId is read from the request body — see the comment at the seam.

Hermetic: the in-memory graph is built once at startup from the seed datasets; no
live Neo4j / LLM / network is touched on the request path (the stub generator
synthesizes straight from the graph slice).
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from kg.audit import audit
from kg.auth import serves
from kg.copilot import CopilotForbiddenError, answer_copilot
from kg.exercise_graph import exercise_graph
from kg.graph_store import GraphStore
from kg.guardrails import PRODUCT_DISCLAIMER
from kg.identity import (
    DEV_PRACTITIONER_ID,
    DEV_ROLE_ID,
    Principal,
    Unauthorized,
    resolve_principal,
)
from kg.ingest import load_graph
from kg.models import CopilotQuery, RecommendationRequest
from kg.runtime import recommend
from kg.series import member_series

# ── Server-bound principal: edge authn + anti-IDOR (ADR #8) ───────────────────
# The caller principal is resolved from an AUTHENTICATED identity (OIDC/Cognito
# bearer JWT in prod; the seed demo coach under KG_DEV_AUTH=1), never from the
# request body or the LLM. `require_principal` is the dependency every PHI surface
# depends on; it fails CLOSED (401) when no valid identity is present. SESSION_*
# remain as the dev seed ids (back-compat for callers/tests).
SESSION_PRACTITIONER_ID = DEV_PRACTITIONER_ID
SESSION_ROLE_ID = DEV_ROLE_ID


def require_principal(authorization: str | None = Header(default=None)) -> Principal:
    """Resolve the authenticated, server-bound caller — or 401 (fail-closed)."""
    try:
        return resolve_principal(authorization)
    except Unauthorized as exc:
        raise HTTPException(status_code=401, detail="unauthorized") from exc

_WEB_DIR = Path(__file__).resolve().parents[1] / "web"


@lru_cache(maxsize=1)
def get_store() -> GraphStore:
    """Build the request-path graph store ONCE and reuse it across requests.

    Backend is chosen by environment (the gate-#6 seam):

      * If NEO4J_URI + NEO4J_USER + NEO4J_PASSWORD are all set, build the live
        Neo4j-backed store (`kg.graph_store_neo4j.Neo4jGraph.from_env`) and seed
        it idempotently — `seed_if_empty()` MERGEs the deterministic seed and is
        a no-op once the volume is populated (guarded on a KGNode MATCH count).
      * Otherwise fall back to the in-memory networkx store — the DEFAULT, which
        keeps the whole test suite hermetic (no live Neo4j on the test path).

    Cached so every request reads the SAME store (provenance writes accumulate,
    exactly like the persistent store would). The routes only ever call
    `.read()`/`.write()`, so neither backend changes them.
    """
    if os.getenv("NEO4J_URI") and os.getenv("NEO4J_USER") and os.getenv("NEO4J_PASSWORD"):
        from kg.graph_store_neo4j import Neo4jGraph

        return Neo4jGraph.from_env().seed_if_empty()
    store: GraphStore = load_graph()
    return store


app = FastAPI(
    title="Future KG Coaching API",
    version="1.0.0",
    summary="Graph-grounded, injury-safe workout recommendations (A2-R6/R7/R8).",
)


# ── Security headers (ADR #3/#7) — same-origin only, no framing, strict CSP ────
# The SPA uses an inline <style>/<script>, so style/script need 'unsafe-inline';
# everything else is locked to 'self'. Tightening script-src to nonces/hashes is a
# follow-up. Applied to EVERY response (API JSON + static UI).
_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    h = response.headers
    h.setdefault("Content-Security-Policy", _CSP)
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    h.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    return response


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe — also forces the seed graph to build."""
    get_store()
    return {"status": "ok"}


@app.post("/recommend")
def recommend_endpoint(
    request: RecommendationRequest,
    principal: Principal = Depends(require_principal),
) -> JSONResponse:
    """Run the pipeline for one ask and return the seam RecommendationResponse.

    Request body: {memberId, ask, timeWindowMin?}.

    NOTE (anti-IDOR): in production `memberId` is bound from the authenticated
    session principal, NOT read from the body. v1 demo has no auth layer, so the
    body carries it; practitionerId/roleId are ALWAYS server-bound (above) and
    are never accepted from the client. The body memberId is AUTHORIZED against
    the server-bound caller's caseload (mirrors /copilot) before any context is
    walked — a pull off-caseload is FORBIDDEN (403) and leaks nothing.
    """
    store = get_store()
    allowed = serves(store.read(), principal.practitioner_id, request.memberId)
    audit(
        "recommend",
        practitioner_id=principal.practitioner_id,
        role_id=principal.role_id,
        member_id=request.memberId,
        outcome="allowed" if allowed else "forbidden",
    )
    if not allowed:
        return JSONResponse(
            status_code=403,
            content={"detail": "forbidden: member is not on the caller's caseload"},
        )
    response = recommend(
        store,
        request,
        practitioner_id=principal.practitioner_id,
        role_id=principal.role_id,
    )
    # GENERIC dump — do not reshape `explanation` (or any field) by hand. by_alias
    # so GraphEdge.source serializes under "from" per the frozen seam.
    payload: dict[str, Any] = response.model_dump(by_alias=True)
    if not payload.get("productDisclaimer"):
        payload["productDisclaimer"] = PRODUCT_DISCLAIMER
    return JSONResponse(content=payload)


@app.post("/copilot")
def copilot_endpoint(
    query: CopilotQuery,
    principal: Principal = Depends(require_principal),
) -> JSONResponse:
    """Grounded coach copilot (A2-R19). The caller principal is SERVER-BOUND
    (anti-IDOR); the body memberId is authorized against that principal's
    caseload (Practitioner -FOR_MEMBER-> Member) before any PHI is walked. A pull
    for a member off the caller's caseload is FORBIDDEN (403) and leaks nothing.
    No practitioner/role is ever accepted from the client."""
    store = get_store()
    try:
        answer = answer_copilot(
            store, query, practitioner_id=principal.practitioner_id
        )
    except CopilotForbiddenError:
        audit(
            "copilot",
            practitioner_id=principal.practitioner_id,
            role_id=principal.role_id,
            member_id=query.memberId,
            outcome="forbidden",
        )
        return JSONResponse(
            status_code=403,
            content={"detail": "forbidden: member is not on the caller's caseload"},
        )
    audit(
        "copilot",
        practitioner_id=principal.practitioner_id,
        role_id=principal.role_id,
        member_id=query.memberId,
        outcome="allowed",
    )
    payload: dict[str, Any] = answer.model_dump(by_alias=True)
    if not payload.get("productDisclaimer"):
        payload["productDisclaimer"] = PRODUCT_DISCLAIMER
    return JSONResponse(content=payload)


@app.get("/members")
def members_endpoint(
    principal: Principal = Depends(require_principal),
) -> JSONResponse:
    """Caseload roster for the SERVER-BOUND session coach (anti-IDOR).

    Returns ONLY members the session coach SERVES — walked from the
    Practitioner -FOR_MEMBER-> Member edges, NEVER the whole graph (no IDOR: a
    member off the caseload is structurally unreachable here AND 403s on every
    PHI surface). Each entry carries enough to hydrate the dashboard's left-rail
    snapshot WITHOUT a second call; per-member series come from /series and the
    brief from /copilot. Every field is a walked node prop."""
    g = get_store().read()
    roster = [
        member
        for mid in g.neighbors(principal.practitioner_id, "FOR_MEMBER")
        if (member := _member_snapshot(g, mid)) is not None
    ]
    roster.sort(key=lambda m: m["name"])
    audit(
        "members",
        practitioner_id=principal.practitioner_id,
        role_id=principal.role_id,
        member_id=None,
        outcome="allowed",
    )
    return JSONResponse(content=roster)


def _member_snapshot(g: Any, member_id: str) -> dict[str, Any] | None:
    """Left-rail snapshot for one member, hydrated from walked node props."""
    node = g.get_node(member_id)
    if node is None or node.type != "Member":
        return None
    p = node.props
    injuries = [
        {"region": c.props.get("region"), "status": c.props.get("status")}
        for e in g.out_edges(member_id, "HAS_CONDITION")
        if (c := g.get_node(e.to)) is not None
    ]
    equipment = sorted(
        e.props.get("label")
        for eid in g.neighbors(member_id, "OWNS_EQUIPMENT")
        if (e := g.get_node(eid)) is not None and e.props.get("label")
    )
    return {
        "memberId": member_id,
        "name": p.get("name"),
        "age": p.get("age"),
        "memberSince": p.get("member_since"),
        "goals": list(p.get("goals") or []),
        "injuries": injuries,
        "equipment": equipment,
        "sessionPref": p.get("session_pref"),
    }


@app.get("/series/{member_id}")
def series_endpoint(
    member_id: str,
    principal: Principal = Depends(require_principal),
) -> JSONResponse:
    """Deterministic chart series (A2-R19). Caseload-authorized against the
    SERVER-BOUND caller (anti-IDOR): a pull for a member off the caller's caseload
    is FORBIDDEN (403, generic) and leaks nothing. Every point is a walked node
    prop — no synthesized values."""
    store = get_store()
    allowed = serves(store.read(), principal.practitioner_id, member_id)
    audit(
        "series",
        practitioner_id=principal.practitioner_id,
        role_id=principal.role_id,
        member_id=member_id,
        outcome="allowed" if allowed else "forbidden",
    )
    if not allowed:
        return JSONResponse(
            status_code=403,
            content={"detail": "forbidden: member is not on the caller's caseload"},
        )
    return JSONResponse(content=member_series(store.read(), member_id))


@app.get("/exercise/{exercise_id}/graph")
def exercise_graph_endpoint(
    exercise_id: str,
    memberId: str,
    principal: Principal = Depends(require_principal),
) -> JSONResponse:
    """Read-only exercise mini-graph in the context of ONE member (v1.2).

    Caseload-authorized against the SERVER-BOUND caller (anti-IDOR), exactly like
    the other PHI surfaces: a pull for a member off the caller's caseload is
    FORBIDDEN (403, generic) before any context is walked. Returns the seam
    ExerciseGraph — the exercise node + its movement/anatomy/equipment neighbors,
    each tagged contraindicated for this member from the SAME safety closure the
    recommendation pipeline uses. 404 when the exercise id is unknown."""
    store = get_store()
    allowed = serves(store.read(), principal.practitioner_id, memberId)
    audit(
        "exercise_graph",
        practitioner_id=principal.practitioner_id,
        role_id=principal.role_id,
        member_id=memberId,
        outcome="allowed" if allowed else "forbidden",
    )
    if not allowed:
        return JSONResponse(
            status_code=403,
            content={"detail": "forbidden: member is not on the caller's caseload"},
        )
    graph = exercise_graph(store.read(), exercise_id, memberId)
    if graph is None:
        return JSONResponse(status_code=404, content={"detail": "exercise not found"})
    return JSONResponse(content=graph.model_dump(by_alias=True))


# ── Static single-page UI ─────────────────────────────────────────────────────
# Mounted LAST so /recommend + /copilot + /health win. Serves web/index.html at "/".
if _WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(_WEB_DIR), html=True), name="web")
