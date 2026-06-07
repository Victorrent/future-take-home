"""Three DETERMINISTIC workout tracks over ONE safety-filtered candidate pool (v1.2).

THE CROWN-JEWEL INVARIANT: all three tracks (de-load / standard / progress) draw
from the SAME `RetrievedContextSlice.candidateExercises` — the pool the safety
closure already filtered — and each RE-ASSERTS the closure (0 contraindicated in
every track). Safety is NOT a track axis; the track only changes the PRESCRIPTION.

Tracks differ along two deterministic axes, never an LLM pick:
  1. a prescription BAND — sets x reps x rest + an RPE target.
  2. a light SELECTION TILT within the safe set by the catalog's `priority_tier`
     (de-load prefers lower-tier / supported / isometric same-pattern options;
     progress prefers higher-tier). The tilt is a STABLE sort whose tie-break is
     the slice rank then id, so when tiers are uniform every track selects the
     SAME safe exercises in the SAME order — only the band differs.

The recommended track is chosen by `default_track` (the graph-default rule),
which reads member-context nodes (adherence trend / avg sleep / injury status)
and cites them in the reason.
"""

from __future__ import annotations

from dataclasses import dataclass

from kg.graph_store import ReadGraph
from kg.models import (
    AdherenceTrend,
    ScoredExercise,
    TrackId,
    WorkoutBlock,
    WorkoutExercise,
)

# Avg-sleep threshold (hours) below which recovery is the priority (de-load).
SLEEP_DELOAD_FLOOR = 6.5
# Avg-sleep threshold (hours) at/above which progression is unlocked.
SLEEP_PROGRESS_FLOOR = 7.0
# Injury statuses that force conservative loading regardless of other signals.
ACUTE_INJURY_STATUSES = frozenset({"recovering", "monitoring", "acute"})


@dataclass(frozen=True)
class Band:
    """A prescription band for the MAIN block + the track's RPE target."""

    id: TrackId
    label: str
    rpe_target: str
    sets: int
    reps: str
    rest: str
    # priority_tier sort direction: +1 prefers LOWER tier (de-load), -1 HIGHER
    # tier (progress), 0 keeps the slice rank order (standard).
    tier_tilt: int


# The three frozen bands. Standard keeps the historical stub prescription so the
# mirrored top-level workout is back-compatible; de-load eases it, progress
# pushes it (+1 set, reps high-end, shorter rest, a tempo cue, higher RPE).
BANDS: dict[TrackId, Band] = {
    "deload": Band(
        id="deload", label="De-load", rpe_target="RPE 5-6",
        sets=2, reps="8", rest="120s", tier_tilt=1,
    ),
    "standard": Band(
        id="standard", label="Standard", rpe_target="RPE 7",
        sets=3, reps="8-12", rest="90s", tier_tilt=0,
    ),
    "progress": Band(
        id="progress", label="Progress", rpe_target="RPE 8",
        sets=4, reps="12", rest="60s · 3-1-1 tempo", tier_tilt=-1,
    ),
}

TRACK_ORDER: tuple[TrackId, ...] = ("deload", "standard", "progress")


@dataclass(frozen=True)
class DurationBand:
    """How the requested time window scales the MAIN block (functional duration).

    `main_cap` caps the number of MAIN exercises a session can hold; `set_delta`
    nudges the per-band set count so a short window also trims volume per move.
    Warmup/cooldown stay 1 each (the fixed bookends); the window only sizes the
    work that fills the available minutes — so a 10-min and a 120-min request
    produce genuinely different sessions over the SAME safe pool.
    """

    name: str
    main_cap: int
    set_delta: int


# Deterministic bands over the validated 5..120-minute window (inclusive edges).
_DURATION_BANDS: tuple[tuple[int, DurationBand], ...] = (
    (20, DurationBand("short", main_cap=1, set_delta=-1)),
    (45, DurationBand("compact", main_cap=2, set_delta=0)),
    (75, DurationBand("standard", main_cap=4, set_delta=0)),
    (120, DurationBand("extended", main_cap=6, set_delta=1)),
)


def duration_band(time_window_min: int) -> DurationBand:
    """Map a validated minute window to its deterministic band (last band catches
    anything up to the validated MAX)."""
    for upper, band in _DURATION_BANDS:
        if time_window_min <= upper:
            return band
    return _DURATION_BANDS[-1][1]


def _priority_tier(g: ReadGraph, exercise_id: str) -> float:
    node = g.get_node(exercise_id)
    val = node.props.get("priority_tier") if node is not None else None
    return float(val) if isinstance(val, (int, float)) else 99.0


def select_for_band(
    g: ReadGraph, candidates: list[ScoredExercise], band: Band
) -> list[ScoredExercise]:
    """Order the SAME safe pool for a band: tier tilt first, then slice rank, id.

    The tilt is `tier_tilt * priority_tier`; with a uniform catalog this term is
    constant so the order collapses to (-score, id) — identical across tracks.
    The list is never trimmed: the pool is the same safe set for every track.
    """
    return sorted(
        candidates,
        key=lambda s: (band.tier_tilt * _priority_tier(g, s.exerciseId), -s.score, s.exerciseId),
    )


def band_blocks(
    ordered: list[ScoredExercise],
    band: Band,
    duration: DurationBand | None = None,
) -> list[WorkoutBlock]:
    """Phase-split the band-ordered candidates and stamp the band prescription.

    Same deterministic warmup/main/cooldown split as the stub generator; the MAIN
    block carries the band's sets x reps x rest. Warmup/cooldown stay conservative
    (they are not the band's loading stimulus) but ride the same track. `duration`
    (when given) caps the MAIN count and nudges the set volume to fit the window —
    so the time window is FUNCTIONAL, not inert.
    """
    from kg.generate import _split_for_blocks

    main_sets = max(1, band.sets + duration.set_delta) if duration else band.sets

    def _ex(s: ScoredExercise, sets: int, reps: str, rest: str) -> WorkoutExercise:
        return WorkoutExercise(
            exerciseId=s.exerciseId, name=s.name, sets=sets, reps=reps, rest=rest
        )

    warmup, main, cooldown = _split_for_blocks(ordered)
    if duration is not None:
        main = main[: duration.main_cap]
    blocks: list[WorkoutBlock] = []
    if warmup:
        blocks.append(WorkoutBlock(
            phase="warmup", exercises=[_ex(s, 1, "10", "30s") for s in warmup]
        ))
    blocks.append(WorkoutBlock(
        phase="main",
        exercises=[_ex(s, main_sets, band.reps, band.rest) for s in main],
    ))
    if cooldown:
        blocks.append(WorkoutBlock(
            phase="cooldown", exercises=[_ex(s, 1, "hold 30s", "—") for s in cooldown]
        ))
    return blocks


# ── graph-default rule (deterministic, over member-context nodes) ─────────────
def _adherence_trend(g: ReadGraph, member_id: str) -> AdherenceTrend | None:
    points = [
        n for e in g.out_edges(member_id, "HAS_ADHERENCE_POINT")
        if (n := g.get_node(e.to)) is not None
    ]
    if not points:
        return None
    points.sort(key=lambda n: str(n.props["week_of"]))
    first, last = int(points[0].props["pct"]), int(points[-1].props["pct"])
    if last > first:
        return "improving"
    if last < first:
        return "declining"
    return "flat"


def _avg_sleep(g: ReadGraph, member_id: str) -> float | None:
    edges = g.out_edges(member_id, "HAS_SLEEP_SUMMARY")
    node = g.get_node(edges[0].to) if edges else None
    if node is None:
        return None
    val = node.props.get("avg_hours")
    return float(val) if isinstance(val, (int, float)) else None


def _injury_statuses(g: ReadGraph, member_id: str) -> list[str]:
    return [
        str(n.props.get("status") or "")
        for e in g.out_edges(member_id, "HAS_CONDITION")
        if (n := g.get_node(e.to)) is not None
    ]


def default_track(g: ReadGraph, member_id: str) -> tuple[TrackId, str]:
    """Pick the recommended track + a grounded reason citing the member's nodes.

    Rule (deterministic, over member-context nodes):
      * injury recovering/monitoring OR adherence declining OR avg sleep < 6.5h
        -> DE-LOAD.
      * adherence improving AND avg sleep >= 7 AND no acute injury -> PROGRESS.
      * else -> STANDARD.
    """
    trend = _adherence_trend(g, member_id)
    sleep = _avg_sleep(g, member_id)
    statuses = _injury_statuses(g, member_id)
    acute = [s for s in statuses if s in ACUTE_INJURY_STATUSES]

    deload_signals: list[str] = []
    if acute:
        deload_signals.append(f"injury status '{acute[0]}'")
    if trend == "declining":
        deload_signals.append("adherence trend declining")
    if sleep is not None and sleep < SLEEP_DELOAD_FLOOR:
        deload_signals.append(f"average sleep {sleep}h (< {SLEEP_DELOAD_FLOOR}h)")
    if deload_signals:
        return "deload", (
            "Recommending De-load: " + ", ".join(deload_signals)
            + " — prioritize recovery before re-loading."
        )

    if trend == "improving" and sleep is not None and sleep >= SLEEP_PROGRESS_FLOOR and not acute:
        return "progress", (
            f"Recommending Progress: adherence improving, average sleep {sleep}h "
            f"(>= {SLEEP_PROGRESS_FLOOR}h), and no acute injury — ready to push load."
        )

    bits = []
    if trend is not None:
        bits.append(f"adherence {trend}")
    if sleep is not None:
        bits.append(f"average sleep {sleep}h")
    detail = ", ".join(bits) or "stable baseline signals"
    return "standard", (
        f"Recommending Standard: {detail} — maintain the current training load."
    )
