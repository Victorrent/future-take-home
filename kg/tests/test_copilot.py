"""feature_6 / A2-R19 — grounded coach Copilot (RED before green).

This file is written BEFORE `kg.copilot` (and the four member-context node
families it walks) exist. The import

    from kg.copilot import Copilot, QUICK_PROMPTS, answer_copilot

is what makes this suite RED right now (ModuleNotFoundError). Do NOT implement
the copilot to make this pass yet — the red run is the deliverable for this
stage.

What the copilot must prove (BUILD CONTRACT §3, seam `a2-wireframe.ts` §9):

  The copilot answers three FROZEN quick prompts ('morning_brief',
  'adherence_trend', 'sleep_recovery') by DETERMINISTIC GRAPH WALKS over the
  member_context subgraph — no LLM, no fabrication, no datetime.now()/random.
  Every figure in `answer` is read from a node prop it walked; every emitted
  `GraphPath` in `groundedIn` has >=1 node AND >=1 edge reflecting a real
  `MemberEdgeType` relationship. When a signal is absent, the answer STATES the
  limit and sets `thinContext=True` — it never invents the missing fact.

PoLP: the copilot is constructed from `store.read()` (a `ReadGraph`) and never
holds a writer. Hermetic: in-memory graph only — no Neo4j, no LLM, no network.

Mutation-provable: the churn test ingests the seed, then clones a store with the
`HAS_CHURN_SIGNAL` edge withheld, and asserts the answer flips (`churn` present
-> None, `thinContext` flips True, no `review_risk` task, no churn path). The
figure-grounding tests parse the answer's numbers back to the walked node props,
so if the AdherencePoint/SleepSummary ingest were removed the assertions go red.
"""

from __future__ import annotations

import re
import typing

import pytest

from kg.copilot import QUICK_PROMPTS, Copilot, answer_copilot, quick_prompts
from kg.graph_store import InMemoryGraph, ReadGraph
from kg.ingest import load_graph
from kg.models import CopilotQuery, GraphEdge, GraphNode, GraphPath, MemberEdgeType

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"  # Jordan Rivera (seed), declining adherence
# The seed session coach — serves every seed member. `serves` fails closed, so an
# explicit principal is REQUIRED (no implicit-trust path).
COACH = "prac_coach_01j8f3kh2np8r0vwxy3z4q"
PROMPT_IDS = ("morning_brief", "adherence_trend", "sleep_recovery")

# Ground-truth seed facts (from data/member-context.json) the answers must mirror.
SEED_ADHERENCE = [
    ("2026-05-12", 100),
    ("2026-05-19", 100),
    ("2026-05-26", 75),
    ("2026-06-02", 50),
]
SEED_SLEEP = [6.1, 5.4, 7.2, 6.0, 5.1, 7.8, 6.3]
SEED_SLEEP_AVG = "6.27"  # round(sum/7, 2)
SEED_NIGHTS_BELOW_7 = 5  # 6.1,5.4,6.0,5.1,6.3 < 7
SEED_SESSION_TITLE = "Lower Body - Bands & DB"
SEED_SESSION_DATE = "2026-06-03"
SEED_CHURN_LEVEL = "elevated"
SEED_CHURN_REASONS = [
    "Weekly adherence fell from 100% to 50% over 2 weeks",
    "One skipped session with a fatigue/work explanation",
    "Login frequency down vs. prior month",
]
TREND_WORDS = ("improving", "declining", "flat")


# ── Helpers ───────────────────────────────────────────────────────────────────
def _copilot() -> Copilot:
    store = load_graph()
    return Copilot(store.read(), COACH)  # PoLP: copilot gets ONLY the read handle.


def _query(prompt_id: str, member_id: str = SEED_MEMBER) -> CopilotQuery:
    return CopilotQuery(memberId=member_id, quickPromptId=prompt_id, ask="")


def _assert_nonempty_path(path: GraphPath) -> None:
    """A grounded GraphPath traces to a real relationship: >=1 node AND >=1 edge."""
    assert isinstance(path, GraphPath)
    assert path.nodes, "groundedIn GraphPath must have >=1 node"
    assert path.edges, (
        "groundedIn GraphPath must have >=1 edge — a grounded answer traces to a "
        "graph RELATIONSHIP, not a bare node or prose"
    )
    assert path.summary, "grounded path must carry a non-empty summary"


def _store_without_edge_type(member_id: str, edge_type: str) -> InMemoryGraph:
    """Ingest the seed, then clone EVERY node/edge into a fresh store EXCEPT the
    member's outgoing edges of `edge_type`. Used for mutation-provable tests:
    withholding HAS_CHURN_SIGNAL must flip the churn answer to thinContext."""
    src = load_graph()
    read = src.read()
    clone = InMemoryGraph()
    w = clone.write()

    # Copy nodes verbatim via the read handle's traversal (nodes_by_type over the
    # seam node types would be brittle).
    seen_nodes: set[str] = set()

    def _copy_node(node_id: str) -> None:
        if node_id in seen_nodes:
            return
        node = read.get_node(node_id)
        if node is None:
            return
        w.add_node(
            GraphNode(id=node.id, graph=node.graph, type=node.type, props=dict(node.props))
        )
        seen_nodes.add(node_id)

    # Walk every member edge and copy the member + its children + the edges,
    # skipping the withheld edge type.
    _copy_node(member_id)
    for et in (
        "HAS_ADHERENCE_POINT",
        "HAS_SLEEP_SUMMARY",
        "COMPLETED",
        "HAS_CHURN_SIGNAL",
        "HAS_CONDITION",
        "OWNS_EQUIPMENT",
    ):
        for edge in read.out_edges(member_id, et):
            if et == edge_type:
                continue  # withhold this relationship
            _copy_node(edge.to)
            w.add_edge(
                GraphEdge.model_validate(
                    {"from": edge.from_, "to": edge.to, "type": edge.type}
                )
            )

    # Preserve the caseload edge so the bound coach still SERVES the member (auth
    # fails closed otherwise) — the mutation under test is the withheld member
    # relationship, not authorization.
    _copy_node(COACH)
    w.add_edge(
        GraphEdge.model_validate({"from": COACH, "to": member_id, "type": "FOR_MEMBER"})
    )
    return clone


# ── Test 1 — morning brief is reconstructed from walked nodes ─────────────────
def test_morning_brief_is_grounded_in_walked_nodes():
    answer = _copilot().answer(_query("morning_brief"))

    assert answer.answer, "morning brief must produce a non-empty answer"
    assert answer.thinContext is False, "seed member has both signals — not thin"

    # brief.tasks built FROM THE GRAPH, not copied from coach_brief.morning_tasks.
    assert answer.brief is not None
    celebrate = [t for t in answer.brief.tasks if t.type == "celebrate"]
    assert celebrate, "brief must carry a celebrate task for the completed session"
    assert SEED_SESSION_TITLE in celebrate[0].text, (
        "celebrate task must name the real walked WorkoutSession title"
    )

    # churn copied verbatim from the ChurnSignal node props.
    assert answer.churn is not None
    assert answer.churn.level == SEED_CHURN_LEVEL
    assert answer.churn.reasons == SEED_CHURN_REASONS

    # groundedIn: every path non-empty; the two expected edge types are present.
    assert answer.groundedIn, "morning brief must be grounded in >=1 path"
    for path in answer.groundedIn:
        _assert_nonempty_path(path)
    edge_types = {e.type for p in answer.groundedIn for e in p.edges}
    assert "COMPLETED" in edge_types, "celebrate path must walk a COMPLETED edge"
    assert "HAS_CHURN_SIGNAL" in edge_types, "review path must walk HAS_CHURN_SIGNAL"


# ── Test 2 — adherence answer reads ONLY walked pcts (figure-grounding) ───────
def test_adherence_answer_reads_only_walked_pcts():
    cp = _copilot()
    answer = cp.answer(_query("adherence_trend"))

    assert answer.answer
    assert answer.thinContext is False

    # Trend DERIVED from the ordered series (100 -> 50 ⇒ declining), not the JSON
    # `trend` string.
    assert "declining" in answer.answer
    assert "100" in answer.answer and "50" in answer.answer
    assert "4 weeks" in answer.answer

    # ONE grounded path per AdherencePoint walked (4 in seed), each a real
    # HAS_ADHERENCE_POINT edge.
    assert len(answer.groundedIn) == 4
    for path in answer.groundedIn:
        _assert_nonempty_path(path)
        assert any(e.type == "HAS_ADHERENCE_POINT" for e in path.edges)

    # NO FABRICATION: every integer in the answer must be a walked AdherencePoint
    # prop (pct) or the week-count — never an invented number. Pull the pcts off
    # the walked child nodes and assert the answer's numbers are a subset.
    walked_pcts: set[int] = set()
    for path in answer.groundedIn:
        child = path.nodes[-1]
        assert child.type == "AdherencePoint"
        walked_pcts.add(int(child.props["pct"]))
    assert walked_pcts == {100, 75, 50}, "walked pcts must equal the seed series set"

    allowed = walked_pcts | {len(SEED_ADHERENCE)}  # pcts ∪ the "4 weeks" count
    nums_in_answer = {int(n) for n in re.findall(r"\d+", answer.answer)}
    assert nums_in_answer <= allowed, (
        f"answer contains a number not grounded in a walked node: "
        f"{nums_in_answer - allowed}"
    )


# ── Test 3 — sleep answer matches the SleepSummary node props exactly ─────────
def test_sleep_answer_matches_summary_props():
    store = load_graph()
    read = store.read()
    answer = Copilot(read, COACH).answer(_query("sleep_recovery"))

    assert answer.answer
    assert answer.thinContext is False
    assert SEED_SLEEP_AVG in answer.answer, "answer must carry avg_hours 6.27"
    assert "5 of 7" in answer.answer, "answer must carry nights_below_7 over series len"

    # Single grounded path over a real HAS_SLEEP_SUMMARY edge, 2 nodes + 1 edge.
    assert len(answer.groundedIn) == 1
    path = answer.groundedIn[0]
    _assert_nonempty_path(path)
    assert len(path.nodes) == 2 and len(path.edges) == 1
    assert path.edges[0].type == "HAS_SLEEP_SUMMARY"

    # Values equal the SleepSummary node props (read the node back, compare).
    summary_id = path.nodes[-1].id
    summary = read.get_node(summary_id)
    assert summary is not None and summary.type == "SleepSummary"
    assert str(summary.props["avg_hours"]) in answer.answer
    assert int(summary.props["nights_below_7"]) == SEED_NIGHTS_BELOW_7
    assert list(summary.props["hours_last_7"]) == SEED_SLEEP


# ── Test 4 — NO FABRICATION, mutation-provable: remove the ChurnSignal ────────
def test_no_fabrication_mutation_provable_remove_churn_signal():
    # With the ChurnSignal present, the morning brief surfaces churn.
    present = Copilot(load_graph().read(), COACH).answer(_query("morning_brief"))
    assert present.churn is not None, "un-mutated graph must produce churn (grounded)"
    assert present.churn.level == SEED_CHURN_LEVEL

    # Withhold the HAS_CHURN_SIGNAL edge -> the answer MUST flip, never fabricate.
    mutated_store = _store_without_edge_type(SEED_MEMBER, "HAS_CHURN_SIGNAL")
    mutated = Copilot(mutated_store.read(), COACH).answer(_query("morning_brief"))

    assert mutated.churn is None, "no ChurnSignal walked ⇒ churn MUST be None"
    assert mutated.thinContext is True, "missing churn signal ⇒ thinContext"
    assert "churn" in mutated.answer.lower(), "answer must NAME the missing churn gap"
    mutated_tasks = mutated.brief.tasks if mutated.brief else []
    assert not any(t.type == "review_risk" for t in mutated_tasks), (
        "no review_risk task may be fabricated without a ChurnSignal"
    )
    assert not any(
        e.type == "HAS_CHURN_SIGNAL" for p in mutated.groundedIn for e in p.edges
    ), "no churn path may appear in groundedIn when the signal was withheld"


# ── Test 5 — thinContext on absent adherence (no fabricated trend) ────────────
def test_thin_context_on_absent_adherence():
    # A member node with NO AdherencePoint edges (custom fixture via WriteGraph),
    # but ON the bound coach's caseload so auth admits it and the GROUNDING logic
    # (not authz) is what's under test.
    store = InMemoryGraph()
    w = store.write()
    w.add_node(
        GraphNode(
            id=SEED_MEMBER, graph="member_context", type="Member",
            props={"name": "Jordan Rivera"},
        )
    )
    w.add_node(GraphNode(id=COACH, graph="member_context", type="Practitioner", props={}))
    w.add_edge(GraphEdge.model_validate({"from": COACH, "to": SEED_MEMBER, "type": "FOR_MEMBER"}))

    answer = Copilot(store.read(), COACH).answer(_query("adherence_trend"))

    assert answer.groundedIn == [], "no adherence points ⇒ no grounded paths"
    assert answer.thinContext is True
    assert "adherence" in answer.answer.lower()
    # Never guess a trend when there's no history to read.
    assert not any(w in answer.answer.lower() for w in TREND_WORDS), (
        "must NOT emit a trend conclusion with no adherence history"
    )


# ── Test 6 — an off-caseload member is REFUSED, not a thin-context oracle ──────
def test_off_caseload_member_is_refused_not_thin_context():
    """Auth fails closed: a member NOT on the bound coach's caseload (here, one that
    doesn't exist) is REFUSED before any walk — so an attacker can't use the
    thin-context response as a member-existence oracle. The refusal carries no id."""
    from kg.copilot import CopilotForbiddenError

    cp = _copilot()
    for prompt_id in PROMPT_IDS:
        with pytest.raises(CopilotForbiddenError) as exc:
            cp.answer(_query(prompt_id, member_id="mbr_DOES_NOT_EXIST"))
        assert "mbr_DOES_NOT_EXIST" not in str(exc.value), "refusal must leak no member id"


# ── Test 7 — determinism: same query twice ⇒ byte-identical answer+grounding ──
def test_determinism_same_query_identical_answer_and_grounding():
    cp = _copilot()
    for prompt_id in PROMPT_IDS:
        a1 = cp.answer(_query(prompt_id))
        a2 = cp.answer(_query(prompt_id))
        assert a1.model_dump(by_alias=True) == a2.model_dump(by_alias=True), (
            f"{prompt_id}: answer/groundedIn/brief/churn must be deterministic "
            "(no datetime.now()/random/iteration-order dependence)"
        )


# ── Test 8 — PoLP: Copilot takes ONLY a ReadGraph (no writer crosses) ─────────
def test_polp_copilot_takes_only_readgraph():
    store = load_graph()
    read = store.read()

    # The handle handed in is a ReadGraph with no mutators.
    assert isinstance(read, ReadGraph), "Copilot must be constructed from a ReadGraph"
    assert not hasattr(read, "add_node"), "read handle must expose no add_node"
    assert not hasattr(read, "add_edge"), "read handle must expose no add_edge"
    assert not hasattr(read, "persist_decision_run"), "read handle must expose no writer"

    # Constructs and answers from the read handle alone (never needs store.write()).
    answer = answer_copilot(store, _query("morning_brief"), practitioner_id=COACH)
    assert answer.answer

    # The copilot module imports no WriteGraph (string check, like existing PoLP
    # tests in spirit).
    import inspect

    import kg.copilot as copilot_mod

    src = inspect.getsource(copilot_mod)
    assert "WriteGraph" not in src, "copilot module must not import/reference WriteGraph"


# ── Test 9 — every grounded path is non-empty across all 3 prompts ────────────
def test_every_grounded_path_is_nonempty():
    cp = _copilot()
    member_edge_types = set(typing.get_args(MemberEdgeType))
    for prompt_id in PROMPT_IDS:
        answer = cp.answer(_query(prompt_id))
        assert answer.groundedIn, f"{prompt_id}: seed member must produce >=1 path"
        for path in answer.groundedIn:
            _assert_nonempty_path(path)
            assert {e.type for e in path.edges} & member_edge_types, (
                f"{prompt_id}: every path edge must be a real MemberEdgeType"
            )


# ── Quick-prompt surface: the 3 frozen ids/labels are exposed ─────────────────
def test_quick_prompts_are_the_three_frozen_ids():
    ids = {p.id for p in QUICK_PROMPTS}
    assert ids == set(PROMPT_IDS), "QUICK_PROMPTS must be exactly the 3 frozen ids"
    assert [p.id for p in quick_prompts()] == [p.id for p in QUICK_PROMPTS]
    for p in QUICK_PROMPTS:
        assert p.label and p.ask, "each quick prompt carries a label and an ask"


# ── Anti-IDOR (A2-R25) — the body memberId must be authorized against the ──────
# server-bound caller principal, never trusted blind. The session coach serves
# only the members on its caseload (Practitioner -FOR_MEMBER-> Member); a copilot
# pull for a member OFF that caseload must be refused, leaking ZERO PHI.
SESSION_COACH = "prac_coach_01j8f3kh2np8r0vwxy3z4q"  # mirrors api.main.SESSION_PRACTITIONER_ID
# = ingest.practitioner_id(seed coach_id "coach_01J8F3KH2NP8R0VWXY3Z4Q"); the coach that SERVES
# the seed member (Practitioner -FOR_MEMBER-> Member).


def _store_with_victim() -> InMemoryGraph:
    """Seed graph + a SECOND member (mbr_VICTIM) the session coach does NOT serve.

    The victim carries sensitive PHI (a high churn signal naming a billing
    dispute + a low sleep series). The session coach's caseload includes the seed
    member but NOT the victim, so an authorized copilot must refuse the victim.
    """
    store = load_graph()
    w = store.write()
    w.add_node(GraphNode(
        id="mbr_VICTIM", graph="member_context", type="Member",
        props={"name": "Pat Victim"},
    ))
    w.add_node(GraphNode(
        id="churn_mbr_victim", graph="member_context", type="ChurnSignal",
        props={"level": "high",
               "reasons": ["SENSITIVE: considering cancellation after billing dispute"]},
    ))
    w.add_edge(GraphEdge.model_validate(
        {"from": "mbr_VICTIM", "to": "churn_mbr_victim", "type": "HAS_CHURN_SIGNAL"}))
    w.add_node(GraphNode(
        id="sleep_mbr_victim", graph="member_context", type="SleepSummary",
        props={"hours_last_7": [4.0, 3.5, 4.1, 3.8, 4.2, 3.9, 4.2],
               "avg_hours": 3.96, "nights_below_7": 7},
    ))
    w.add_edge(GraphEdge.model_validate(
        {"from": "mbr_VICTIM", "to": "sleep_mbr_victim", "type": "HAS_SLEEP_SUMMARY"}))
    return store


# ── Test 10 — answer_copilot authorizes the body memberId against the caller ──
def test_copilot_refuses_member_off_caller_caseload():
    """The seam ingests Practitioner -FOR_MEMBER-> the served members. The session
    coach serves the SEED member but not mbr_VICTIM, so an authorized copilot pull
    for the victim must HARD-REFUSE (CopilotForbiddenError) before any PHI is
    walked — never a soft thinContext an attacker could read as 'no data'."""
    from kg.copilot import CopilotForbiddenError

    store = _store_with_victim()

    # On-caseload member: authorized, grounded.
    ok = answer_copilot(
        store, _query("sleep_recovery", member_id=SEED_MEMBER),
        practitioner_id=SESSION_COACH,
    )
    assert ok.thinContext is False
    assert SEED_SLEEP_AVG in ok.answer, "served member must still get a grounded answer"

    # Off-caseload member (victim): MUST refuse — the body memberId is not bound to
    # this caller, so the deny happens before any node is walked and carries no PHI.
    with pytest.raises(CopilotForbiddenError) as exc:
        answer_copilot(
            store, _query("sleep_recovery", member_id="mbr_VICTIM"),
            practitioner_id=SESSION_COACH,
        )
    assert "3.96" not in str(exc.value), "victim sleep avg must NOT leak in the error"
    assert "billing" not in str(exc.value).lower(), "victim churn reason must NOT leak"


# ── Test 11 — every quick prompt enforces the caseload check (no leak path) ────
def test_copilot_caseload_check_covers_all_prompts():
    from kg.copilot import CopilotForbiddenError

    store = _store_with_victim()
    for prompt_id in PROMPT_IDS:
        with pytest.raises(CopilotForbiddenError) as exc:
            answer_copilot(
                store, _query(prompt_id, member_id="mbr_VICTIM"),
                practitioner_id=SESSION_COACH,
            )
        assert "billing" not in str(exc.value).lower(), f"{prompt_id}: churn reason leaked"


# ── Test 12 — anti-IDOR end-to-end: same caller cannot swap the body memberId ──
def test_copilot_endpoint_blocks_cross_member_idor():
    """Live repro of the BYPASS: one TestClient session (server-bound principal
    prac_coach_sam) must NOT be able to pull a second member's PHI just by changing
    the body memberId. Served member -> 200 grounded; un-served member -> 403."""
    from unittest.mock import patch

    from fastapi.testclient import TestClient

    from api.main import app, get_store

    get_store.cache_clear()
    try:
        with patch("api.main.get_store", _store_with_victim):
            with TestClient(app) as c:
                served = c.post("/copilot", json={
                    "memberId": SEED_MEMBER, "quickPromptId": "sleep_recovery"})
                assert served.status_code == 200, served.text
                assert SEED_SLEEP_AVG in served.json()["answer"]

                victim = c.post("/copilot", json={
                    "memberId": "mbr_VICTIM", "quickPromptId": "sleep_recovery"})
                assert victim.status_code == 403, (
                    f"cross-member pull must be FORBIDDEN, got {victim.status_code}: "
                    f"{victim.text}"
                )
                assert "3.96" not in victim.text, "victim sleep avg leaked in 403 body"

                brief = c.post("/copilot", json={
                    "memberId": "mbr_VICTIM", "quickPromptId": "morning_brief"})
                assert brief.status_code == 403
                assert "billing" not in brief.text.lower(), "victim churn reason leaked"
    finally:
        get_store.cache_clear()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
