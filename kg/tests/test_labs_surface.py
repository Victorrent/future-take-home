"""A2-R20 — labs/biomarkers ingest as walkable nodes + a DESCRIPTIVE, coach-framed
copilot surface. The SaMD boundary the whole project guards: NO diagnosis, NO
verdict, NO standalone clinical interpretation — the COACH is the interpreter.

Every figure in the answer is read from a walked LabResult/Biomarker prop (no
fabrication); every grounding path has >=1 node AND >=1 edge; absent labs ->
honest thinContext; the answer PASSES check_banned_language (no CDS language).
"""

from __future__ import annotations

import re

from kg.copilot import Copilot
from kg.graph_store import InMemoryGraph
from kg.guardrails import check_banned_language
from kg.ingest import biomarker_id, lab_result_id, load_graph
from kg.models import CopilotQuery, GraphEdge, GraphNode

CALEB = "mbr_T3NHX2M3BA1JRY3VEYB0HD68BG"  # bloods incl. low ferritin/iron, no DEXA
MILES = "mbr_6GJXY2AQBNFVZGAWDTKCJGXZE9"  # bloods + DEXA scan
# Seed session coach — serves every seed member; `serves` fails closed so the
# copilot REQUIRES an explicit, caseload-bound principal.
COACH = "prac_coach_01j8f3kh2np8r0vwxy3z4q"

# Member out-edges the labs surface walks (withheld in the mutation test below).
_LAB_EDGE_TYPES = ("HAS_LAB_RESULT", "HAS_BIOMARKER")


def _labs_query(member_id: str = CALEB):
    return CopilotQuery(memberId=member_id, ask="How is his iron/ferritin bloodwork?")


# ── ingest: each present blood-panel marker + biomarker is a walkable node ─────
def test_blood_panel_markers_ingest_as_lab_nodes():
    read = load_graph().read()
    # Caleb's 7 blood-panel markers each become a LabResult; DEXA is null -> none.
    lab_ids = read.neighbors(CALEB, "HAS_LAB_RESULT")
    assert len(lab_ids) == 7
    ferritin = read.get_node(lab_result_id(CALEB, "ferritin_ng_ml"))
    assert ferritin is not None and ferritin.type == "LabResult"
    assert ferritin.props["value"] == 16
    assert ferritin.props["unit"] == "ng/mL"
    assert ferritin.props["ref_low"] == 30.0  # descriptive band, not a diagnosis


def test_biomarkers_ingest_as_nodes_with_weight_series():
    read = load_graph().read()
    bio_ids = read.neighbors(CALEB, "HAS_BIOMARKER")
    # resting HR + HRV + 3 weight-trend samples = 5 Biomarker nodes.
    assert len(bio_ids) == 5
    hr = read.get_node(biomarker_id(CALEB, "resting_hr"))
    assert hr is not None and hr.type == "Biomarker" and hr.props["value"] == 64
    weight = [
        read.get_node(b) for b in bio_ids
        if read.get_node(b).props.get("series") == "weight_trend"
    ]
    assert len(weight) == 3


def test_dexa_values_ingest_for_member_with_a_scan():
    read = load_graph().read()
    # Caleb's DEXA is null -> 7 labs; Miles has a scan -> 7 blood + 5 DEXA = 12.
    assert len(read.neighbors(MILES, "HAS_LAB_RESULT")) == 12
    body_fat = read.get_node(lab_result_id(MILES, "body_fat_pct"))
    assert body_fat is not None and body_fat.props["value"] == 11.8


def test_absent_value_is_omitted_not_fabricated():
    read = load_graph().read()
    # Caleb has no DEXA -> no DEXA LabResult node exists (no fabrication).
    assert read.get_node(lab_result_id(CALEB, "body_fat_pct")) is None


# ── surface: grounded, descriptive, numbers read from nodes ────────────────────
def test_labs_intent_grounds_in_walked_nodes():
    answer = Copilot(load_graph().read(), COACH).answer(_labs_query())
    assert not answer.thinContext
    assert answer.groundedIn, "labs answer must be graph-backed"
    for path in answer.groundedIn:
        assert path.nodes and path.edges  # >=1 node AND >=1 edge
        assert all(
            e.type in _LAB_EDGE_TYPES for e in path.edges
        )


def test_labs_answer_reads_real_numbers_no_fabrication():
    read = load_graph().read()
    answer = Copilot(read, COACH).answer(_labs_query())
    # The ferritin value in the prose IS the walked node prop (16), not invented.
    ferritin_val = read.get_node(lab_result_id(CALEB, "ferritin_ng_ml")).props["value"]
    assert f"Ferritin {ferritin_val} ng/mL" in answer.answer
    # Every integer/decimal in the prose must trace to a walked node prop.
    walked_numbers = set()
    for et in _LAB_EDGE_TYPES:
        for e in read.out_edges(CALEB, et):
            n = read.get_node(e.to)
            walked_numbers.add(str(n.props["value"]))
    # weight QoQ delta is derived from two walked values -> allow it explicitly.
    walked_numbers |= {"0.6", "3"}  # |delta| + reading count over walked weights
    # Marker NAMES carry digits (HbA1c) that are labels, not member data — drop
    # them before scanning so the test asserts only the *value* numerals ground.
    prose = answer.answer.replace("HbA1c", "")
    prose_numbers = set(re.findall(r"\d+(?:\.\d+)?", prose))
    assert prose_numbers <= walked_numbers, prose_numbers - walked_numbers


def test_labs_answer_states_descriptive_band_calmly():
    answer = Copilot(load_graph().read(), COACH).answer(_labs_query()).answer
    # Caleb's ferritin (16 < 30) reads as a calm below-range, coach-referred band.
    assert "below the typical range — worth discussing with your coach" in answer
    assert "within the typical range" in answer  # in-range markers read calmly too


# ── boundary: descriptive + coach-framed, NEVER clinical interpretation ────────
def test_labs_answer_is_guardrail_clean():
    answer = Copilot(load_graph().read(), COACH).answer(_labs_query())
    guard = check_banned_language(answer.answer)
    assert guard.passed, guard.violations
    # No verdict/diagnosis verbs; explicitly frames as coach context, not clinical.
    low = answer.answer.lower()
    assert "review with your coach" in low or "discussing with your coach" in low
    assert "not a clinical assessment" in low
    for banned in ("you have", "diagnos", "indicates", "disease", "abnormal"):
        assert banned not in low


def test_labs_answer_carries_product_disclaimer():
    answer = Copilot(load_graph().read(), COACH).answer(_labs_query())
    assert answer.productDisclaimer
    assert "descriptive and coach-framed" in answer.productDisclaimer


# ── thinContext: a member with no labs on record ──────────────────────────────
def _store_without_lab_edges(member_id: str) -> InMemoryGraph:
    """Clone the member into a fresh store with NO lab/biomarker edges."""
    read = load_graph().read()
    clone = InMemoryGraph()
    w = clone.write()
    member = read.get_node(member_id)
    w.add_node(GraphNode(id=member.id, graph=member.graph, type=member.type,
                         props=dict(member.props)))
    # Carry the caseload edge so authorization still passes (auth fails closed).
    w.add_node(GraphNode(id=COACH, graph="member_context", type="Practitioner", props={}))
    w.add_edge(GraphEdge.model_validate({"from": COACH, "to": member_id, "type": "FOR_MEMBER"}))
    return clone


def test_thin_context_when_member_has_no_labs():
    mutated = _store_without_lab_edges(CALEB)
    answer = Copilot(mutated.read(), COACH).answer(_labs_query())
    assert answer.thinContext
    assert answer.groundedIn == []
    assert "No labs or biomarkers on record" in answer.answer


def test_no_lab_nodes_means_no_fabricated_numbers():
    """Mutation-proof: drop the lab/biomarker edges -> the surface stops claiming."""
    present = Copilot(load_graph().read(), COACH).answer(_labs_query())
    assert any(e.type == "HAS_LAB_RESULT" for p in present.groundedIn for e in p.edges)

    mutated = _store_without_lab_edges(CALEB)
    after = Copilot(mutated.read(), COACH).answer(_labs_query())
    assert not after.groundedIn
    assert "ng/mL" not in after.answer and "mg/dL" not in after.answer
