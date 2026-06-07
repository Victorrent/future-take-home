"""Read-only exercise mini-graph for the UI (v1.2).

Builds an `ExerciseGraph` for ONE exercise viewed in the context of ONE member:
the exercise node plus a capped slice of its movement/anatomy/equipment
neighborhood (USES_PATTERN / STRESSES / AFFECTS_REGION / REQUIRES). Each node is
tagged `contraindicated` for that member:

  * the exercise itself is contraindicated iff it is in
    `global_contraindicated(member)` — the SAME crown-jewel closure the
    recommendation pipeline filters on (never re-derived here).
  * a neighbor MovementPattern / Joint / BodyRegion is contraindicated iff the
    member's conditions contraindicate it directly — the concept the closure
    keyed on: Condition -CONTRAINDICATES-> pattern, -SENSITIZES-> joint, and
    (via Joint -PART_OF-> BodyRegion) the joint's region.
  * Equipment nodes are never a safety concept — always contraindicated=false.

PoLP: read-only (`ReadGraph`); no writer ever crosses this boundary.
"""

from __future__ import annotations

from kg.graph_store import ReadGraph
from kg.models import ExerciseGraph, ExerciseGraphEdge, ExerciseGraphNode
from kg.retrieve import global_contraindicated

# Neighbor relationships surfaced, in priority order (safety-relevant first).
_NEIGHBOR_EDGES = ("USES_PATTERN", "STRESSES", "AFFECTS_REGION", "REQUIRES")
# Cap the neighborhood so the mini-graph stays small + deterministic (incl. the
# exercise node itself).
_MAX_NODES = 6


def _label(node) -> str:
    return str(node.props.get("name") or node.props.get("label") or node.id)


def contraindicated_concepts(read_graph: ReadGraph, member_id: str) -> set[str]:
    """Concept node ids (MovementPattern / Joint / BodyRegion) the member's
    conditions contraindicate — the concepts the safety closure keys on."""
    concepts: set[str] = set()
    for cond_id in read_graph.neighbors(member_id, "HAS_CONDITION"):
        concepts |= set(read_graph.neighbors(cond_id, "CONTRAINDICATES"))
        for joint_id in read_graph.neighbors(cond_id, "SENSITIZES"):
            concepts.add(joint_id)
            concepts |= set(read_graph.neighbors(joint_id, "PART_OF"))
    return concepts


def exercise_graph(
    read_graph: ReadGraph, exercise_id: str, member_id: str
) -> ExerciseGraph | None:
    """Build the member-contextual mini-graph, or None if the exercise is absent."""
    ex = read_graph.get_node(exercise_id)
    if ex is None or ex.type != "Exercise":
        return None

    excluded_ex = global_contraindicated(read_graph, member_id)
    bad_concepts = contraindicated_concepts(read_graph, member_id)

    nodes = [
        ExerciseGraphNode(
            id=exercise_id,
            label=_label(ex),
            type=ex.type,
            contraindicated=exercise_id in excluded_ex,
        )
    ]
    seen = {exercise_id}
    edges: list[ExerciseGraphEdge] = []

    for edge_type in _NEIGHBOR_EDGES:
        for edge in read_graph.out_edges(exercise_id, edge_type):
            if len(nodes) >= _MAX_NODES:
                return ExerciseGraph(
                    exerciseId=exercise_id, name=_label(ex), nodes=nodes, edges=edges
                )
            neighbor = read_graph.get_node(edge.to)
            if neighbor is None or edge.to in seen:
                continue
            seen.add(edge.to)
            nodes.append(
                ExerciseGraphNode(
                    id=edge.to,
                    label=_label(neighbor),
                    type=neighbor.type,
                    contraindicated=edge.to in bad_concepts,
                )
            )
            edges.append(
                ExerciseGraphEdge.model_validate(
                    {"from": exercise_id, "to": edge.to, "type": edge_type}
                )
            )

    return ExerciseGraph(
        exerciseId=exercise_id, name=_label(ex), nodes=nodes, edges=edges
    )
