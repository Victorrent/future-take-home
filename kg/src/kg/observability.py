"""Redacted observability spans for the runtime.

The span boundary is default-deny: only explicit, scalar allowlisted fields can
cross it. Member data, prompts, graph slices, workouts, and nested containers are
never serialized into spans.
"""

from __future__ import annotations

import os
from typing import Protocol

ALLOWLIST_KEYS = frozenset(
    {
        "runId",
        "decisionRunId",
        "node",
        "latency_ms",
        "model_id",
        "contraindicated_count",
        "gate_status",
        "status",
        "guardrail_passed",
        "urgent_short_circuit",
    }
)

_SCALAR_TYPES = (str, int, float, bool)


def build_span(node: str, fields: dict) -> dict:
    """Build a flat, redacted span from allowlisted scalar fields only."""
    span: dict = {"node": node}
    for key, value in fields.items():
        if key not in ALLOWLIST_KEYS or key == "node":
            continue
        if isinstance(value, _SCALAR_TYPES):
            span[key] = value
    return span


class Tracer(Protocol):
    """Minimal tracing interface used by the runtime."""

    def emit(self, span: dict) -> None:
        """Emit a redacted span."""


class CapturingTracer:
    """In-memory tracer for tests and local inspection."""

    def __init__(self) -> None:
        self.spans: list[dict] = []

    def emit(self, span: dict) -> None:
        self.spans.append(dict(span))


class LangfuseTracer:
    """Langfuse tracer.

    Export is fail-safe: if Langfuse credentials are missing or export fails,
    tracing becomes a no-op and the recommendation path continues.
    """

    def __init__(self) -> None:
        self._client = None

    def emit(self, span: dict) -> None:
        redacted = build_span(str(span.get("node", "unknown")), span)
        self._export(redacted)

    def _export(self, span: dict) -> None:
        run_id = span.get("runId")
        if not isinstance(run_id, str) or not run_id:
            return None

        client = self._get_client()
        if client is None:
            return None

        try:
            trace_id = client.create_trace_id(seed=run_id)
            with client.start_as_current_observation(
                trace_context={"trace_id": trace_id},
                name=str(span.get("node", "kg-runtime")),
                as_type="span",
                input=span,
                output={"status": span.get("status", "ok")},
                metadata=span,
            ):
                pass
            client.flush()
        except Exception:
            return None
        return None

    def _get_client(self):
        if self._client is not None:
            return self._client

        public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
        secret_key = os.getenv("LANGFUSE_SECRET_KEY")
        host = os.getenv("LANGFUSE_HOST")
        if not public_key or not secret_key or not host:
            return None

        try:
            from langfuse import Langfuse

            self._client = Langfuse(
                public_key=public_key,
                secret_key=secret_key,
                host=host,
            )
        except Exception:
            return None
        return self._client
