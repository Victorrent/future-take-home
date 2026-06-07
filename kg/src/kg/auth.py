"""Shared caseload authorization (anti-IDOR, A2-R25).

ONE check both PHI-walking surfaces (/recommend, /copilot) gate on: does the
SERVER-BOUND caller principal serve the requested member? Authorization FAILS
CLOSED — an UNBOUND (None) principal is DENIED, never waved through; a bound
principal must serve the member (Practitioner -FOR_MEMBER-> Member) or the pull is
refused BEFORE any member context is walked. Every in-process caller must pass an
explicit principal — there is no implicit "trusted" path.

`MemberForbiddenError` carries NO member context — refusing a cross-member pull
must leak ZERO PHI. The API maps it to a generic HTTP 403.
"""

from __future__ import annotations

from kg.graph_store import ReadGraph


class MemberForbiddenError(Exception):
    """Raised when the bound principal does not serve the requested member.

    Bare by design: no memberId in args, so no logger can echo the id.
    """


def serves(read_graph: ReadGraph, practitioner_id: str | None, member_id: str) -> bool:
    """True iff the principal serves this member (FOR_MEMBER caseload).

    Fails CLOSED: an unbound (None) principal is DENIED — no implicit trust path.
    A bound principal must carry a FOR_MEMBER edge to the member.
    """
    if not practitioner_id:
        return False
    return member_id in read_graph.neighbors(practitioner_id, "FOR_MEMBER")
