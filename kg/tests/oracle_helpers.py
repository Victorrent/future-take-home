"""Shared helpers for the assessment oracle test suite."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import pytest

_KG_ROOT = Path(__file__).resolve().parents[1]
_ORACLE_MD = _KG_ROOT / "docs" / "ASSESSMENT_ORACLE.md"

F = TypeVar("F", bound=Callable[..., object])

# Oracle ids with status=deferred in ASSESSMENT_ORACLE.md must have xfail/skip tests.
DEFERRED_ORACLE_IDS: frozenset[str] = frozenset(
    {
        "A-WG-04",
        "B-CP-07",
        "B-CP-08",
        "B-CP-10",
        "B-CP-11",
        "B-KG2-07",
        "BS-07-AUTH",
        "NTH-01",
        "NTH-02",
        "NTH-03",
        "NTH-04",
        "NTH-06",
        "NTH-07",
    }
)


def kg_root() -> Path:
    return _KG_ROOT


def oracle_md_path() -> Path:
    return _ORACLE_MD


def oracle_deferred(reason: str) -> Callable[[F], F]:
    """Mark a deferred spec item — STRICT xfail so it fails LOUDLY (XPASS→FAIL) the
    moment the feature ships, forcing the matrix row + this marker to be updated.
    No silent XPASS: a deferred row that starts passing is an accounting error."""

    def decorator(fn: F) -> F:
        marked = pytest.mark.xfail(strict=True, reason=reason)(fn)
        marked = pytest.mark.oracle(marked)
        return marked  # type: ignore[return-value]

    return decorator


def oracle_skip(reason: str) -> Callable[[F], F]:
    """Structured skip with documented defer reason."""

    def decorator(fn: F) -> F:
        marked = pytest.mark.skip(reason=reason)(fn)
        marked = pytest.mark.oracle(marked)
        return marked  # type: ignore[return-value]

    return decorator


def parse_oracle_matrix(path: Path | None = None) -> list[dict[str, str]]:
    """Parse ASSESSMENT_ORACLE.md pipe table rows into dicts."""
    text = (path or _ORACLE_MD).read_text(encoding="utf-8")
    rows: list[dict[str, str]] = []
    for line in text.splitlines():
        if not line.startswith("|") or line.startswith("| id") or line.startswith("| ---"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        prefixes = ("R-", "A-", "B-", "BS-", "ONT-", "DEL-", "EVAL-", "NTH-", "GR-", "INF-")
        if len(cells) < 6 or not cells[0].startswith(prefixes):
            continue
        rows.append(
            {
                "id": cells[0],
                "source": cells[1],
                "requirement": cells[2],
                "test": cells[3],
                "status": cells[4],
                "notes": cells[5],
            }
        )
    return rows


def exercise_names_in_response(response) -> list[str]:
    names: list[str] = []
    for block in response.workout:
        for ex in block.exercises:
            names.append(ex.name)
    for ex in response.exercises:
        names.append(ex.name)
    return names


def exercise_ids_in_response(response) -> set[str]:
    ids: set[str] = set()
    for block in response.workout:
        for ex in block.exercises:
            ids.add(ex.exerciseId)
    for ex in response.exercises:
        ids.add(ex.exerciseId)
    return ids


def oracle_id_in_source(module_path: Path, oracle_id: str) -> bool:
    text = module_path.read_text(encoding="utf-8")
    markers = ("xfail", "skip", "oracle_skip", "oracle_deferred")
    return oracle_id in text and any(m in text for m in markers)
