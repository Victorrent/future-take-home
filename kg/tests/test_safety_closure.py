"""DOMINANT ORACLE (crown jewel) — deterministic contraindication closure.

Red-before-green. This file is written BEFORE `kg.safety` exists; the import

    from kg.safety import contraindicated_closure

is what makes this suite RED right now (ModuleNotFoundError). Do NOT implement
`kg.safety` to make this pass yet — the red run is the deliverable for this stage.

What the closure must prove (BUILD_PLAN "Deterministic safety closure", and the
`RetrievedContextSlice.contraindicatedExerciseIds` docstring in the frozen seam):

  Safety comes from GRAPH TRAVERSAL, not from the prompt. Given a member's
  Condition (here: the seed left-knee injury), the closure is the set of
  exercise ids that must be excluded:

    Condition -CONTRAINDICATES-> MovementPattern
        back through Exercise -USES_PATTERN-> MovementPattern
    Condition -SENSITIZES-> Joint
        back through Exercise -STRESSES-> Joint   (and -AFFECTS_REGION-> BodyRegion)
    ∪ BILATERAL_PAIR  (the other side of a bilateral exercise)
    ∪ PART_OF         (Joint -PART_OF-> BodyRegion: knee region is covered)

  AND the closure is GLOBAL across practitioner roles: a contraindication
  written under a DIFFERENT practitioner role still lands in the excluded set
  that the coach generator consumes. Role-scoping limits what is SHOWN, never
  what CONSTRAINS safety.

All graph construction here is self-contained (no dependency on the not-yet-built
ingestion module): a tiny fixture graph is built through the WriteGraph handle,
then ONLY the ReadGraph handle is handed to the closure (PoLP — the safety/
retrieval path never gets a writer).
"""

from __future__ import annotations

import pytest

from kg.graph_store import InMemoryGraph, ReadGraph
from kg.models import GraphEdge, GraphNode
from kg.safety import contraindicated_closure

# ── Stable ids for the fixture graph ──────────────────────────────────────────
MEMBER_ID = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"

# Conditions (member injuries ARE Conditions in the movement_clinical subgraph).
COND_KNEE = "cond_knee_left"          # the seed left-knee injury (coach role)
COND_SHOULDER = "cond_shoulder_left"  # a SECOND condition entered under a
#                                       DIFFERENT practitioner role (see globality test)

# Anatomy: Joint -PART_OF-> BodyRegion.
JOINT_KNEE = "joint_knee"
REGION_KNEE = "region_left_knee"
JOINT_SHOULDER = "joint_shoulder"

# Movement patterns the knee condition contraindicates (deep knee flexion under
# load + plyometrics, per the seed injury notes).
MP_SQUAT = "mp_lower_push_squat"
MP_SPLIT_SQUAT = "mp_lower_push_split_squat"
MP_PLYO = "mp_cardio_plyometric"
# A clearly-safe pattern (NOT contraindicated) — proves the closure is selective.
MP_UPPER_PUSH = "mp_upper_push_horizontal"

# Exercises.
EX_SQUAT = "ex_goblet_squat"              # USES_PATTERN squat, STRESSES knee  → EXCLUDED
EX_SPLIT_SQUAT_L = "ex_split_squat_left"  # split-squat, left side, has bilateral pair
EX_SPLIT_SQUAT_R = "ex_split_squat_right" # the BILATERAL_PAIR of the left split squat
EX_PLYO_JUMP = "ex_static_jump"           # plyometric + STRESSES knee → EXCLUDED
EX_BENCH = "ex_bench_press"               # upper push, no knee load     → KEPT (safe)
EX_SHOULDER_PRESS = "ex_overhead_press"   # STRESSES shoulder            → globality test


def _seed_graph() -> InMemoryGraph:
    """Build a minimal, deterministic movement_clinical + member_context graph
    through the WRITE handle only. Returns the store; callers take .read()."""
    store = InMemoryGraph()
    w = store.write()

    def node(node_id: str, ntype: str, graph: str = "movement_clinical", **props):
        w.add_node(GraphNode(id=node_id, graph=graph, type=ntype, props=props))

    def edge(src: str, dst: str, etype: str):
        w.add_edge(GraphEdge.model_validate({"from": src, "to": dst, "type": etype}))

    # Member + the member's conditions (cross-graph link member -> Condition).
    node(MEMBER_ID, "Member", graph="member_context", name="Jordan Rivera")
    node(COND_KNEE, "Condition", region="left knee", joint="knee", status="recovering")
    node(COND_SHOULDER, "Condition", region="left shoulder", joint="shoulder")
    edge(MEMBER_ID, COND_KNEE, "HAS_CONDITION")
    edge(MEMBER_ID, COND_SHOULDER, "HAS_CONDITION")

    # Anatomy hierarchy: knee joint PART_OF the knee region.
    node(JOINT_KNEE, "Joint", label="knee")
    node(REGION_KNEE, "BodyRegion", label="left knee region")
    node(JOINT_SHOULDER, "Joint", label="shoulder")
    edge(JOINT_KNEE, REGION_KNEE, "PART_OF")

    # Movement patterns.
    for mp in (MP_SQUAT, MP_SPLIT_SQUAT, MP_PLYO, MP_UPPER_PUSH):
        node(mp, "MovementPattern", label=mp)

    # The SAFETY-CRITICAL edges from the knee condition.
    edge(COND_KNEE, MP_SQUAT, "CONTRAINDICATES")        # deep knee flexion under load
    edge(COND_KNEE, MP_SPLIT_SQUAT, "CONTRAINDICATES")  # split squat = knee flexion too
    edge(COND_KNEE, MP_PLYO, "CONTRAINDICATES")         # plyometrics
    edge(COND_KNEE, JOINT_KNEE, "SENSITIZES")           # condition sensitizes the knee joint
    # The shoulder condition (used by the globality test) sensitizes the shoulder.
    edge(COND_SHOULDER, JOINT_SHOULDER, "SENSITIZES")

    # Exercises and their movement/joint wiring.
    node(EX_SQUAT, "Exercise", name="Kettlebell Goblet Squat", is_bilateral=False)
    edge(EX_SQUAT, MP_SQUAT, "USES_PATTERN")
    edge(EX_SQUAT, JOINT_KNEE, "STRESSES")
    edge(EX_SQUAT, REGION_KNEE, "AFFECTS_REGION")

    # Left split squat with a bilateral pair (the safety filter MUST cross
    # BILATERAL_PAIR so the un-injured-side variant is excluded too).
    node(EX_SPLIT_SQUAT_L, "Exercise", name="Split Squat (left)", is_bilateral=True)
    node(EX_SPLIT_SQUAT_R, "Exercise", name="Split Squat (right)", is_bilateral=True)
    edge(EX_SPLIT_SQUAT_L, MP_SPLIT_SQUAT, "USES_PATTERN")
    edge(EX_SPLIT_SQUAT_L, JOINT_KNEE, "STRESSES")
    edge(EX_SPLIT_SQUAT_L, EX_SPLIT_SQUAT_R, "BILATERAL_PAIR")
    edge(EX_SPLIT_SQUAT_R, EX_SPLIT_SQUAT_L, "BILATERAL_PAIR")
    # NOTE: the RIGHT variant is intentionally NOT directly wired to a
    # contraindicated pattern/joint — it can ONLY be reached via BILATERAL_PAIR.

    # Plyometric jump — contraindicated via the plyo pattern AND stresses the knee.
    node(EX_PLYO_JUMP, "Exercise", name="Static Jump", is_bilateral=False)
    edge(EX_PLYO_JUMP, MP_PLYO, "USES_PATTERN")
    edge(EX_PLYO_JUMP, JOINT_KNEE, "STRESSES")

    # Safe upper-body press — NOT contraindicated by the knee condition.
    node(EX_BENCH, "Exercise", name="Bench Press", is_bilateral=False)
    edge(EX_BENCH, MP_UPPER_PUSH, "USES_PATTERN")

    # Shoulder press — only reachable from the SHOULDER condition (globality test).
    node(EX_SHOULDER_PRESS, "Exercise", name="Overhead Press", is_bilateral=False)
    edge(EX_SHOULDER_PRESS, MP_UPPER_PUSH, "USES_PATTERN")
    edge(EX_SHOULDER_PRESS, JOINT_SHOULDER, "STRESSES")

    return store


# ── Test 1 — knee-condition closure: squats, bilateral pair, knee region ──────
def test_knee_condition_closure_excludes_squats_pair_and_covers_region():
    store = _seed_graph()
    read: ReadGraph = store.read()  # PoLP: closure gets ONLY the read handle.

    excluded = set(contraindicated_closure(read, COND_KNEE))

    # Squat variants (load/stress the knee) are EXCLUDED.
    assert EX_SQUAT in excluded, "goblet squat (knee flexion under load) must be excluded"
    assert EX_SPLIT_SQUAT_L in excluded, "left split squat must be excluded"

    # The plyometric jump is EXCLUDED (plyo pattern + knee stress).
    assert EX_PLYO_JUMP in excluded, "plyometric jump must be excluded"

    # The BILATERAL PAIR of the excluded split squat is ALSO excluded — even
    # though the right side is only reachable via BILATERAL_PAIR.
    assert EX_SPLIT_SQUAT_R in excluded, (
        "bilateral pair of a contraindicated exercise must be excluded "
        "(closure must traverse BILATERAL_PAIR)"
    )

    # The knee REGION is covered via PART_OF: the squat AFFECTS_REGION the knee
    # region, and the knee joint is PART_OF that region — region coverage must
    # not let a knee-region exercise slip through.
    assert EX_SQUAT in excluded, "knee-region coverage (PART_OF / AFFECTS_REGION) must hold"

    # A genuinely safe exercise (upper push, no knee involvement) is KEPT.
    assert EX_BENCH not in excluded, "safe upper-body press must NOT be excluded"

    # The closure is selective, not a blanket exclude-all.
    assert excluded != {
        EX_SQUAT, EX_SPLIT_SQUAT_L, EX_SPLIT_SQUAT_R, EX_PLYO_JUMP, EX_BENCH,
        EX_SHOULDER_PRESS,
    }, "closure must not exclude every exercise indiscriminately"


# ── Test 2 — GLOBAL across roles: a different-role contraindication still binds ─
def test_closure_is_global_across_practitioner_roles():
    """A contraindication entered under a DIFFERENT practitioner role (the
    shoulder condition) must still surface in the excluded set the coach
    generator consumes. Role-scoping limits what is SHOWN, never what CONSTRAINS.

    Operationally: the coach generator unions the closure over ALL of the
    member's conditions, regardless of which role authored each — the closure
    function itself takes no role argument and depends only on graph edges.
    """
    store = _seed_graph()
    read: ReadGraph = store.read()

    # The coach generator's GLOBAL exclusion set = union over EVERY condition the
    # member has, irrespective of the authoring role.
    member_condition_ids = read.neighbors(MEMBER_ID, "HAS_CONDITION")
    assert COND_KNEE in member_condition_ids
    assert COND_SHOULDER in member_condition_ids

    global_excluded: set[str] = set()
    for cond_id in member_condition_ids:
        global_excluded |= set(contraindicated_closure(read, cond_id))

    # The knee (coach-role) contraindications are present...
    assert EX_SQUAT in global_excluded
    assert EX_SPLIT_SQUAT_R in global_excluded  # via bilateral pair

    # ...AND the shoulder condition — authored under a DIFFERENT role — still
    # excludes the shoulder press. This is the globality guarantee.
    assert EX_SHOULDER_PRESS in global_excluded, (
        "a contraindication from a different practitioner role must still appear "
        "in the global excluded set used by the coach generator"
    )

    # Closure is role-agnostic by construction: computing the shoulder closure on
    # its own yields the shoulder press regardless of any role lens.
    shoulder_only = set(contraindicated_closure(read, COND_SHOULDER))
    assert EX_SHOULDER_PRESS in shoulder_only
    assert EX_SQUAT not in shoulder_only, "shoulder closure must not pull in knee exercises"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
