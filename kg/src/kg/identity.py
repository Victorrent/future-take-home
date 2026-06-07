"""Edge authentication — resolve the SERVER-BOUND principal (ADR #8, anti-IDOR seam).

`kg.auth.serves` already binds practitioner/role server-side and authorizes the
body `memberId` against the caseload. This module supplies the MISSING piece:
WHO the server-bound principal is, proven by an authenticated identity instead of
a hardcoded demo coach.

Resolution order:
  * If an IdP is configured (`KG_OIDC_JWKS_URL`) — a Cognito/OIDC bearer JWT is
    verified (RS256 via JWKS, `iss`/`aud`/`exp`) and mapped to a Principal;
    absent/invalid token -> Unauthorized. This is the PHI / production posture.
  * Else — bind the seed demo coach (ASSESSMENT allows mock auth; data is
    synthetic). Set `KG_DEV_AUTH=0` to force fail-closed even without an IdP.

So local runs work out of the box (mock auth), and configuring `KG_OIDC_*` makes
the surface fail-closed for real PHI. PyJWT is imported lazily so the mock/test
paths need no crypto deps and stay hermetic.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

# Dev seed principal — the demo coach that SERVES the seed caseload. Bound ONLY
# when KG_DEV_AUTH=1 (synthetic data); never a production identity.
DEV_PRACTITIONER_ID = "prac_coach_01j8f3kh2np8r0vwxy3z4q"
DEV_ROLE_ID = "role_coach"


@dataclass(frozen=True)
class Principal:
    """The authenticated, server-bound caller. No client/LLM ever sets these."""

    practitioner_id: str
    role_id: str


class Unauthorized(Exception):
    """No valid authenticated principal could be resolved (API maps to 401)."""


def resolve_principal(authorization: str | None) -> Principal:
    """Resolve the server-bound Principal, fail-closed.

    `authorization` is the raw `Authorization` header value (e.g. "Bearer <jwt>").
    """
    jwks_url = os.getenv("KG_OIDC_JWKS_URL")
    if jwks_url:
        token = _bearer(authorization)
        if token is None:
            raise Unauthorized("missing bearer token")
        claims = _verify_jwt(token, jwks_url)
        practitioner_id = claims.get("custom:practitionerId") or claims.get("sub")
        role_id = _role_from_claims(claims)
        if not practitioner_id or not role_id:
            raise Unauthorized("token missing principal claims")
        return Principal(str(practitioner_id), str(role_id))

    # No IdP configured → mock principal (ASSESSMENT: "mock auth is fine"; data is
    # synthetic). KG_DEV_AUTH=0 forces fail-closed for staging/integration tests.
    if os.getenv("KG_DEV_AUTH", "1") != "0":
        return Principal(DEV_PRACTITIONER_ID, DEV_ROLE_ID)
    raise Unauthorized("no identity provider configured")


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    return parts[1].strip()


def _role_from_claims(claims: dict) -> str | None:
    groups = claims.get("cognito:groups") or claims.get("roles")
    if isinstance(groups, list) and groups:
        return str(groups[0])
    if isinstance(groups, str) and groups:
        return groups
    return claims.get("custom:roleId")


def _verify_jwt(token: str, jwks_url: str) -> dict:
    """Verify an RS256 OIDC JWT against the provider JWKS. Lazy-imports PyJWT."""
    try:
        import jwt  # PyJWT[crypto] — lazy so dev/test need no crypto deps
        from jwt import PyJWKClient
    except Exception as exc:  # pragma: no cover - import guard
        raise Unauthorized("jwt verification unavailable") from exc

    try:
        signing_key = PyJWKClient(jwks_url).get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=os.getenv("KG_OIDC_AUDIENCE"),
            issuer=os.getenv("KG_OIDC_ISSUER"),
            options={"require": ["exp"]},
        )
    except Exception as exc:
        raise Unauthorized("invalid token") from exc
