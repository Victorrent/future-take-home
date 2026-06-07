"""Neo4j boot-time seeding must CONVERGE a partial seed (hermetic — no live DB).

The old `node_count() == 0` guard was wrong: a crash mid-seed leaves a NON-empty
but INCOMPLETE volume that the empty-check skips forever. `seed_if_incomplete`
compares the persisted Exercise count to the catalog manifest and re-runs the
idempotent (MERGE-by-id) `populate_graph` on any shortfall.

We drive `Neo4jGraph` with a FAKE read/write injected via `__new__` so nothing
imports the `neo4j` driver — the production seam (`seed_if_incomplete`) is exercised
exactly, only the storage is stubbed.
"""

from __future__ import annotations

import json

from kg.graph_store_neo4j import Neo4jGraph
from kg.ingest import EXERCISES_PATH

_EXPECTED_EXERCISES = len(json.loads(EXERCISES_PATH.read_text()))


class _FakeWrite:
    def __init__(self) -> None:
        self.constraints_called = 0
        self.populated = 0

    def ensure_constraints(self) -> None:
        self.constraints_called += 1


class _FakeRead:
    def __init__(self, exercise_count: int) -> None:
        self._exercise_count = exercise_count

    def type_count(self, node_type: str) -> int:
        return self._exercise_count if node_type == "Exercise" else 0

    def node_count(self) -> int:
        return self._exercise_count


def _store(exercise_count: int) -> tuple[Neo4jGraph, _FakeWrite]:
    g = Neo4jGraph.__new__(Neo4jGraph)  # bypass the driver-importing __init__
    write = _FakeWrite()
    g._read = _FakeRead(exercise_count)  # type: ignore[attr-defined]
    g._write = write  # type: ignore[attr-defined]
    return g, write


def _patch_populate(monkeypatch, write: _FakeWrite) -> None:
    def _fake_populate(w, *a, **k):
        assert w is write, "populate must write through the store's write handle"
        write.populated += 1

    monkeypatch.setattr("kg.ingest.populate_graph", _fake_populate)


def test_empty_volume_is_seeded(monkeypatch):
    g, write = _store(exercise_count=0)
    _patch_populate(monkeypatch, write)
    assert g.seed_if_incomplete() is g
    assert write.populated == 1
    assert write.constraints_called == 1


def test_partial_volume_is_reseeded_to_converge(monkeypatch):
    # The bug: a non-empty but INCOMPLETE volume (crash mid-seed) must re-seed.
    g, write = _store(exercise_count=_EXPECTED_EXERCISES - 1)
    _patch_populate(monkeypatch, write)
    g.seed_if_incomplete()
    assert write.populated == 1, "a partial seed MUST converge, not be skipped"


def test_complete_volume_is_not_reseeded(monkeypatch):
    g, write = _store(exercise_count=_EXPECTED_EXERCISES)
    _patch_populate(monkeypatch, write)
    g.seed_if_incomplete()
    assert write.populated == 0, "a complete volume is a no-op (idempotent warm path)"
    assert write.constraints_called == 1, "constraints are still asserted on every boot"
