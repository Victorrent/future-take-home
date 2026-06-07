"""Equipment availability + the regression-ladder substitution (deterministic, graph-grounded).

A member only gets exercises whose REQUIRED equipment they have. Eligibility is the simple set
relation **required ⊆ available** — and `available` is a PARAMETER, not hardcoded to gym tools. That
is the forward-compat seam for the planned travel/hotel layer (DECISIONS.md): environmental objects
(chair, towel, wall, luggage) with `AFFORDS` capabilities just join the `available` set — this logic
is unchanged.

Substitution scales the load ladder DOWN — barbell → dumbbell/kettlebell → bodyweight — by SAME
movement pattern, staying equipment-eligible AND injury-safe. It COMPOSES with `kg.safety`: a
substitute is never contraindicated. When the ladder is exhausted (no eligible, non-contraindicated,
same-pattern option) it returns None — the caller states the limit; we never fabricate.

PoLP: read-only (`ReadGraph`).
"""

from __future__ import annotations

from dataclasses import dataclass

from kg.graph_store import ReadGraph
from kg.models import ExerciseAlternative, GraphPath

# Cap on the manual swap fan-out returned to the picker (real seed fan-out is
# small; this keeps the visible set bounded and deterministic).
MAX_ALTERNATIVES = 6


def owned_equipment(read_graph: ReadGraph, member_id: str) -> set[str]:
    """Equipment node ids the member OWNS_EQUIPMENT (the member's `available` set)."""
    return set(read_graph.neighbors(member_id, "OWNS_EQUIPMENT"))


def required_equipment(read_graph: ReadGraph, exercise_id: str) -> set[str]:
    """Equipment node ids an exercise REQUIRES (empty ⇒ bodyweight)."""
    return set(read_graph.neighbors(exercise_id, "REQUIRES"))


def is_equipment_eligible(read_graph: ReadGraph, exercise_id: str, available: set[str]) -> bool:
    """required ⊆ available. Bodyweight (no required equipment) is always eligible."""
    return required_equipment(read_graph, exercise_id) <= set(available)


@dataclass(frozen=True)
class Substitution:
    replaces: str        # the original (unavailable) exercise id
    exerciseId: str      # the chosen substitute
    reason: str
    path: GraphPath      # provenance: original-REQUIRES->missing ; substitute-USES_PATTERN->shared


def _patterns(read_graph: ReadGraph, exercise_id: str) -> set[str]:
    return {e.to for e in read_graph.out_edges(exercise_id, "USES_PATTERN")}


def _muscles(read_graph: ReadGraph, exercise_id: str) -> set[str]:
    node = read_graph.get_node(exercise_id)
    return set(node.props.get("muscle_groups") or []) if node is not None else set()


def _name(read_graph: ReadGraph, exercise_id: str) -> str:
    node = read_graph.get_node(exercise_id)
    if node is None:
        return exercise_id
    return str(node.props.get("name") or node.props.get("label") or exercise_id)


def _priority(read_graph: ReadGraph, exercise_id: str) -> float:
    node = read_graph.get_node(exercise_id)
    val = node.props.get("priority_tier") if node is not None else None
    return float(val) if isinstance(val, (int, float)) else 99.0


def _ranked_same_pattern(
    read_graph: ReadGraph,
    exercise_id: str,
    available: set[str],
    contraindicated: set[str],
) -> list[str]:
    """Deterministic ranked candidate ids: same movement pattern as `exercise_id`,
    equipment-eligible (required ⊆ available), NOT contraindicated, != original.
    The ONE place the tie key lives — both substitute() and alternatives() reuse it.
    Empty list when the original has no movement pattern (no basis for a sibling)."""
    target_patterns = _patterns(read_graph, exercise_id)
    if not target_patterns:
        return []
    avail = set(available)
    orig_muscles = _muscles(read_graph, exercise_id)
    ranked: list[tuple[int, int, int, float, str]] = []
    for ex in read_graph.nodes_by_type("Exercise"):
        cand = ex.id
        if cand == exercise_id or cand in contraindicated:
            continue
        if not is_equipment_eligible(read_graph, cand, avail):
            continue
        shared = target_patterns & _patterns(read_graph, cand)
        if not shared:
            continue
        ranked.append((
            -len(shared),
            -len(orig_muscles & _muscles(read_graph, cand)),
            -len(required_equipment(read_graph, cand) & avail),
            _priority(read_graph, cand),
            cand,
        ))
    ranked.sort()
    return [r[-1] for r in ranked]


def substitute(
    read_graph: ReadGraph,
    exercise_id: str,
    available: set[str],
    contraindicated: set[str],
) -> Substitution | None:
    """Best same-pattern, equipment-eligible, injury-safe substitute; scale down only as needed.

    Ranking (an explicit key list — a future `context=travel` re-weight bolts on here): prefer the
    most shared movement patterns, then mechanical closeness (muscle overlap), then the variant that
    keeps the MOST owned load (a goblet DB/KB squat over pure bodyweight, if owned — scale down only
    as far as necessary), then catalog priority, then a deterministic id tiebreak.
    """
    avail = set(available)
    ranked = _ranked_same_pattern(read_graph, exercise_id, avail, contraindicated)
    if not ranked:
        return None  # ladder exhausted — caller states the limit, never fabricates
    sub_id = ranked[0]
    target_patterns = _patterns(read_graph, exercise_id)

    missing = sorted(required_equipment(read_graph, exercise_id) - avail)
    shared_pattern = sorted(target_patterns & _patterns(read_graph, sub_id))[0]
    edges = []
    for e in read_graph.out_edges(exercise_id, "REQUIRES"):
        if e.to in missing:
            edges.append(e)
            break
    for e in read_graph.out_edges(sub_id, "USES_PATTERN"):
        if e.to == shared_pattern:
            edges.append(e)
            break
    nodes = [
        n for n in (
            read_graph.get_node(exercise_id),
            read_graph.get_node(sub_id),
            read_graph.get_node(shared_pattern),
        ) if n is not None
    ]
    reason = (
        f"'{_name(read_graph, exercise_id)}' requires unavailable equipment "
        f"{[m.split('equip_')[-1] for m in missing]} → substituted "
        f"'{_name(read_graph, sub_id)}' (same movement pattern, equipment-eligible, injury-safe)"
    )
    return Substitution(
        replaces=exercise_id, exerciseId=sub_id, reason=reason,
        path=GraphPath(nodes=nodes, edges=edges, summary=reason),
    )


def alternatives(
    read_graph: ReadGraph,
    exercise_id: str,
    available: set[str],
    contraindicated: set[str],
    exclude: frozenset[str] = frozenset(),
) -> list[ExerciseAlternative]:
    """Full ranked list of same-pattern, equipment-eligible, injury-safe swap
    candidates for `exercise_id` — the MANUAL sibling of substitute(). Filters
    (self + contraindicated + exclude) FIRST, THEN caps at MAX_ALTERNATIVES, so an
    excluded id never silently shrinks the visible set below the cap. Each carries
    the shared movement-pattern label and a 2-edge GraphPath (original-USES_PATTERN->
    shared, candidate-USES_PATTERN->shared) for graphCitation. [] when the exercise
    has no movement pattern — never fabricates a cross-pattern match."""
    target_patterns = _patterns(read_graph, exercise_id)
    if not target_patterns:
        return []
    ranked = [c for c in _ranked_same_pattern(
        read_graph, exercise_id, available, contraindicated) if c not in exclude]
    orig_node = read_graph.get_node(exercise_id)
    out: list[ExerciseAlternative] = []
    for cand in ranked[:MAX_ALTERNATIVES]:
        shared = sorted(target_patterns & _patterns(read_graph, cand))[0]
        nodes = [n for n in (orig_node, read_graph.get_node(cand),
                             read_graph.get_node(shared)) if n is not None]
        edges = []
        for src in (exercise_id, cand):
            for e in read_graph.out_edges(src, "USES_PATTERN"):
                if e.to == shared:
                    edges.append(e)
                    break
        out.append(ExerciseAlternative(
            exerciseId=cand,
            name=_name(read_graph, cand),
            sharedPattern=_name(read_graph, shared),
            muscleGroups=sorted(_muscles(read_graph, cand)),
            path=GraphPath(nodes=nodes, edges=edges,
                summary=f"'{_name(read_graph, exercise_id)}' and '{_name(read_graph, cand)}'"
                        f" share movement pattern '{_name(read_graph, shared)}'"),
        ))
    return out
