"""Deterministic longitudinal series for the coach dashboard charts.

Read-only walks over the member_context subgraph — every point is a node prop,
never a synthesized value. No wall-clock now (`datetime.now`), no randomness; the
only date handling is parsing node props to bucket COMPLETED sessions into the
adherence week windows. Absent nodes yield empty series (the UI states the limit).

PoLP: handed ONLY a `ReadGraph` (no writer ever crosses this boundary).
"""

from __future__ import annotations

from typing import Any

from kg.graph_store import ReadGraph


def member_series(g: ReadGraph, member_id: str) -> dict[str, Any]:
    """Grounded {adherence, sleep, engagement} series for one member.

    adherence:   {weekOf, pct} per HAS_ADHERENCE_POINT, sorted by week.
    sleep:       the SleepSummary.hours_last_7 list (one summary per member).
    engagement:  {weekOf, completed} — COMPLETED WorkoutSessions bucketed into the
                 half-open adherence week windows [week, next_week).
    """
    adherence = _adherence(g, member_id)
    sleep = _sleep(g, member_id)
    engagement = _engagement(g, member_id, adherence)
    return {
        "memberId": member_id,
        "adherence": adherence,
        "sleep": sleep,
        "engagement": engagement,
    }


def _adherence(g: ReadGraph, member_id: str) -> list[dict[str, Any]]:
    points = [
        g.get_node(e.to) for e in g.out_edges(member_id, "HAS_ADHERENCE_POINT")
    ]
    points = [n for n in points if n is not None]
    points.sort(key=lambda n: str(n.props["week_of"]))
    return [
        {"weekOf": str(n.props["week_of"]), "pct": n.props["pct"]} for n in points
    ]


def _sleep(g: ReadGraph, member_id: str) -> list[float]:
    edges = g.out_edges(member_id, "HAS_SLEEP_SUMMARY")
    summary = g.get_node(edges[0].to) if edges else None
    if summary is None:
        return []
    return [float(h) for h in summary.props.get("hours_last_7", [])]


def _engagement(
    g: ReadGraph, member_id: str, adherence: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Count COMPLETED sessions whose date falls in each [week, next_week) window.

    The last window is open-ended ([last_week, +∞)). Comparison is lexical on the
    ISO date strings already stored on the nodes — no wall-clock, no parsing math.
    """
    weeks = [row["weekOf"] for row in adherence]
    if not weeks:
        return []
    bounds = list(zip(weeks, weeks[1:] + [None], strict=True))  # (week, next_week | None)

    completed_dates = [
        str(n.props["date"])
        for e in g.out_edges(member_id, "COMPLETED")
        if (n := g.get_node(e.to)) is not None and n.props.get("completed")
    ]

    out: list[dict[str, Any]] = []
    for week, nxt in bounds:
        count = sum(
            1 for d in completed_dates if d >= week and (nxt is None or d < nxt)
        )
        out.append({"weekOf": week, "completed": count})
    return out
