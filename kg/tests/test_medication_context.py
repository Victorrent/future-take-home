"""GLP-1 medication layer — graph-backed, coach-framed, CDS-boundary-safe.

A member's GLP-1 use is a walkable Medication node (member_context), NOT prose:
  Member -TAKES_MEDICATION-> Medication
The coach copilot surfaces ACTIVE medications in the morning brief as a grounded,
coach-framed task (training adaptation only — never a medication directive).
"""

from __future__ import annotations

from kg.copilot import Copilot
from kg.graph_store import InMemoryGraph
from kg.guardrails import check_banned_language
from kg.ingest import load_graph, medication_id
from kg.models import CopilotQuery, GraphEdge, GraphNode

JORDAN = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # seed member, on GLP-1
# Seed session coach — serves every seed member (auth fails closed; principal required).
COACH = "prac_coach_01j8f3kh2np8r0vwxy3z4q"

# Member out-edge types the morning brief walks (the medication one is withheld
# in the mutation test to prove the task is reconstructed, never fabricated).
_MEMBER_EDGE_TYPES = (
    "HAS_ADHERENCE_POINT", "HAS_SLEEP_SUMMARY", "COMPLETED",
    "HAS_CHURN_SIGNAL", "HAS_CONDITION", "TAKES_MEDICATION",
)


def _query(member_id: str = JORDAN):
    return CopilotQuery(memberId=member_id, quickPromptId="morning_brief")


def _store_without_edge_type(member_id: str, edge_type: str) -> InMemoryGraph:
    """Clone the member subgraph into a fresh store, withholding `edge_type`."""
    read = load_graph().read()
    clone = InMemoryGraph()
    w = clone.write()
    def _copy(node: GraphNode) -> None:
        w.add_node(GraphNode(id=node.id, graph=node.graph, type=node.type, props=dict(node.props)))

    _copy(read.get_node(member_id))
    for et in _MEMBER_EDGE_TYPES:
        if et == edge_type:
            continue
        for edge in read.out_edges(member_id, et):
            child = read.get_node(edge.to)
            if child is not None:
                _copy(child)
            w.add_edge(edge)
    # Preserve the caseload edge so the bound coach still serves the member
    # (auth fails closed; the mutation under test is the withheld edge, not authz).
    w.add_node(GraphNode(id=COACH, graph="member_context", type="Practitioner", props={}))
    w.add_edge(GraphEdge.model_validate({"from": COACH, "to": member_id, "type": "FOR_MEMBER"}))
    return clone


# ── ingest: GLP-1 is a graph node + typed edge, not buried JSON ────────────────
def test_glp1_is_a_walkable_medication_node():
    read = load_graph().read()
    med_id = medication_id(JORDAN, "med_glp1_semaglutide")
    med = read.get_node(med_id)
    assert med is not None and med.type == "Medication"
    assert med.props["class_id"] == "drugclass_glp1_ra"
    assert med.props["status"] == "active"
    assert med.props["indication"] == "weight_management"

    # The member TAKES_MEDICATION the node (the walkable authorization-free edge).
    targets = read.neighbors(JORDAN, "TAKES_MEDICATION")
    assert med_id in targets


# ── morning brief: surfaced as a grounded, coach-framed task ───────────────────
def test_morning_brief_surfaces_grounded_medication_task():
    answer = Copilot(load_graph().read(), COACH).answer(_query())

    assert answer.brief is not None
    med_tasks = [t for t in answer.brief.tasks if t.type == "medication"]
    assert med_tasks, "brief must surface the active GLP-1 medication context"

    # The task is grounded in a real TAKES_MEDICATION traversal (auditable).
    med_paths = [
        p for p in answer.groundedIn
        if any(e.type == "TAKES_MEDICATION" for e in p.edges)
    ]
    assert med_paths, "medication task must be backed by a TAKES_MEDICATION path"
    assert "glp-1" in answer.answer.lower()


# ── CDS boundary: coach-framed, never a medication directive ───────────────────
def test_medication_surface_is_cds_boundary_safe():
    answer = Copilot(load_graph().read(), COACH).answer(_query())
    assert check_banned_language(answer.answer).passed, (
        "brief answer must not direct medication changes / prescribe / diagnose"
    )
    for task in (answer.brief.tasks if answer.brief else []):
        assert check_banned_language(task.text).passed, (
            f"task text breaches the CDS language policy: {task.text}"
        )


# ── no fabrication: drop the edge -> the task disappears (mutation-proof) ──────
def test_medication_task_vanishes_when_edge_withheld():
    present = Copilot(load_graph().read(), COACH).answer(_query())
    assert any(t.type == "medication" for t in present.brief.tasks)

    mutated = _store_without_edge_type(JORDAN, "TAKES_MEDICATION")
    after = Copilot(mutated.read(), COACH).answer(_query())
    assert not any(
        t.type == "medication" for t in (after.brief.tasks if after.brief else [])
    ), "medication task must be reconstructed from the graph, not fabricated"
    assert not any(
        e.type == "TAKES_MEDICATION" for p in after.groundedIn for e in p.edges
    ), "no medication path may appear when the edge was withheld"
