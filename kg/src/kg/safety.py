"""Deterministic safety closure — the dominant oracle (crown jewel).

Safety comes from GRAPH TRAVERSAL, not from the prompt. Given a member's
Condition, `contraindicated_closure` returns the set of exercise ids that must
be excluded from any recommendation. The traversal is pure and deterministic:
no LLM, no scoring, no I/O — only edges already in the graph.

Closure definition (mirrors the `RetrievedContextSlice.contraindicatedExerciseIds`
docstring in the frozen seam and the BUILD_PLAN "Deterministic safety closure"):

    Condition -CONTRAINDICATES-> MovementPattern
        reached back through Exercise -USES_PATTERN-> MovementPattern
    Condition -SENSITIZES-> Joint
        reached back through Exercise -STRESSES-> Joint
        AND, via the anatomy hierarchy Joint -PART_OF-> BodyRegion,
        reached back through Exercise -AFFECTS_REGION-> BodyRegion
    ∪ BILATERAL_PAIR   (the other side of any excluded bilateral exercise)

The closure is GLOBAL across practitioner roles by construction: it takes no
role argument and depends only on graph edges. The coach generator unions the
closure over EVERY one of a member's conditions — role-scoping limits what is
SHOWN, never what CONSTRAINS safety.

PoLP: the closure is handed ONLY a `ReadGraph` (read-only traversal). It never
holds a writer.
"""

from __future__ import annotations

from kg.graph_store import ReadGraph

# Edge types the closure traverses (declared for clarity / single source).
_CONTRAINDICATES = "CONTRAINDICATES"   # Condition -> MovementPattern
_SENSITIZES = "SENSITIZES"             # Condition -> Joint
_PART_OF = "PART_OF"                   # Joint -> BodyRegion
_USES_PATTERN = "USES_PATTERN"         # Exercise -> MovementPattern
_STRESSES = "STRESSES"                 # Exercise -> Joint
_AFFECTS_REGION = "AFFECTS_REGION"     # Exercise -> BodyRegion
_BILATERAL_PAIR = "BILATERAL_PAIR"     # Exercise -> Exercise


def _exercises_using(read_graph: ReadGraph, target_id: str, edge_type: str) -> set[str]:
    """Exercise ids that point at `target_id` via `edge_type` (incoming edges)."""
    return {edge.from_ for edge in read_graph.in_edges(target_id, edge_type)}


def contraindicated_closure(read_graph: ReadGraph, condition_id: str) -> set[str]:
    """Set of exercise ids contraindicated by a single Condition.

    Pure, deterministic graph traversal. Given a Condition node id, returns the
    closed set of exercise ids that load/stress what the condition contraindicates
    or sensitizes — including the bilateral pair of every excluded exercise.

    Args:
        read_graph: read-only graph handle (PoLP — no writer).
        condition_id: a Condition node id (a member injury IS a Condition).

    Returns:
        The set of contraindicated exercise ids (possibly empty).
    """
    if not read_graph.has_node(condition_id):
        return set()

    excluded: set[str] = set()

    # 1 · Condition -CONTRAINDICATES-> MovementPattern : exclude every exercise
    #     that USES_PATTERN one of those patterns.
    for pattern_id in read_graph.neighbors(condition_id, _CONTRAINDICATES):
        excluded |= _exercises_using(read_graph, pattern_id, _USES_PATTERN)

    # 2 · Condition -SENSITIZES-> Joint : exclude exercises that STRESS the joint,
    #     and (via the anatomy hierarchy Joint -PART_OF-> BodyRegion) exercises
    #     that AFFECT_REGION the joint's body region.
    for joint_id in read_graph.neighbors(condition_id, _SENSITIZES):
        excluded |= _exercises_using(read_graph, joint_id, _STRESSES)
        for region_id in read_graph.neighbors(joint_id, _PART_OF):
            excluded |= _exercises_using(read_graph, region_id, _AFFECTS_REGION)

    # 3 · Bilateral closure: the other side of any excluded bilateral exercise is
    #     also excluded — even when reachable ONLY via BILATERAL_PAIR. Iterate to
    #     a fixed point so chains of paired variants are fully covered.
    frontier = set(excluded)
    while frontier:
        next_frontier: set[str] = set()
        for ex_id in frontier:
            for pair_id in read_graph.neighbors(ex_id, _BILATERAL_PAIR):
                if pair_id not in excluded:
                    excluded.add(pair_id)
                    next_frontier.add(pair_id)
        frontier = next_frontier

    return excluded
