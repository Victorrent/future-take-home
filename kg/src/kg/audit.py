"""PHI-access audit trail (HIPAA §164.312(b), ADR #9).

DISTINCT from `kg.observability` — that is the default-deny EXTERNAL span boundary
(no memberId ever crosses it). This is an INTERNAL compliance record that
DELIBERATELY records which member was accessed by whom, answering "who saw which
member's data, when, and was it allowed?". Member/coach ids are opaque ULIDs with
no PII (DECISIONS #11), so a record carries NO name and NO clinical content — only
ids, action, and outcome.

Append-only by contract: a sink must never mutate or delete prior records. In prod
route the `kg.audit` logger to an append-only, retained store (CloudWatch Logs with
a retention policy, or immutable S3) per ADR #9.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Protocol

_logger = logging.getLogger("kg.audit")


@dataclass(frozen=True)
class AuditEvent:
    ts: str  # ISO-8601 UTC
    practitioner_id: str
    role_id: str | None
    action: str  # recommend | copilot | series | members
    member_id: str | None
    outcome: str  # allowed | forbidden


class AuditSink(Protocol):
    def record(self, event: AuditEvent) -> None: ...


class LoggingAuditSink:
    """Append-only sink → one structured JSON line on the `kg.audit` logger."""

    def record(self, event: AuditEvent) -> None:
        _logger.info(json.dumps(asdict(event), sort_keys=True))


class CapturingAuditSink:
    """In-memory sink for tests."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)


_sink: AuditSink = LoggingAuditSink()


def set_sink(sink: AuditSink) -> None:
    """Swap the process audit sink (tests / alternate backends)."""
    global _sink
    _sink = sink


def audit(
    action: str,
    *,
    practitioner_id: str,
    role_id: str | None,
    member_id: str | None,
    outcome: str,
) -> None:
    """Record one PHI-access event (allowed or forbidden)."""
    _sink.record(
        AuditEvent(
            ts=datetime.now(UTC).isoformat(),
            practitioner_id=practitioner_id,
            role_id=role_id,
            action=action,
            member_id=member_id,
            outcome=outcome,
        )
    )
