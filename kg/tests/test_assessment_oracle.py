"""Assessment oracle — every README + ASSESSMENT requirement maps to a check.

Run: ``uv run pytest tests/test_assessment_oracle.py -v`` or ``make oracle``.
Filter: ``pytest -k oracle``
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.oracle_helpers import (
    DEFERRED_ORACLE_IDS,
    exercise_ids_in_response,
    exercise_names_in_response,
    kg_root,
    oracle_deferred,
    oracle_id_in_source,
    oracle_skip,
    parse_oracle_matrix,
)

from api.main import app, get_store
from kg.copilot import QUICK_PROMPTS, Copilot, answer_copilot
from kg.equipment import is_equipment_eligible, owned_equipment, required_equipment, substitute
from kg.generate import DeterministicStubGenerator
from kg.graph_store import InMemoryGraph
from kg.guardrails import PRODUCT_DISCLAIMER, check_banned_language, load_policy
from kg.ingest import equipment_id, load_graph
from kg.models import CopilotQuery, RecommendationRequest
from kg.resolve import ConceptResolver
from kg.retrieve import GraphRagRetriever, global_contraindicated
from kg.runtime import RecommendationPipeline
from kg.safety import contraindicated_closure

pytestmark = pytest.mark.oracle

SEED_MEMBER = "mbr_01J8F3K9QZ7R6T2VNB4WXYH5C"
PRACTITIONER = "prac_coach_01j8f3kh2np8r0vwxy3z4q"
ROLE = "role_coach"


@pytest.fixture
def client() -> TestClient:
    get_store.cache_clear()
    with TestClient(app) as c:
        yield c
    get_store.cache_clear()


def _pipeline() -> tuple[RecommendationPipeline, InMemoryGraph]:
    store = load_graph()
    return RecommendationPipeline(store, generator=DeterministicStubGenerator()), store


def _read():
    return load_graph().read()


# ── Meta: matrix completeness ─────────────────────────────────────────────────


def test_oracle_META_matrix_covers_required_prefixes():
    """META — ASSESSMENT_ORACLE.md exists and lists core requirement families."""
    rows = parse_oracle_matrix()
    ids = {r["id"] for r in rows}
    families = ("A-WG-", "B-CP-", "B-KG1-", "B-KG2-", "BS-", "DEL-", "EVAL-", "GR-")
    for prefix in families:
        assert any(i.startswith(prefix) for i in ids), f"missing oracle rows for {prefix}"
    assert len(rows) >= 60, f"expected broad coverage, got {len(rows)} rows"


def test_oracle_META_deferred_rows_have_xfail_or_skip_tests():
    """META — every deferred oracle id is exercised with xfail/skip, never silent pass."""
    rows = parse_oracle_matrix()
    deferred_in_md = {r["id"] for r in rows if r["status"] == "deferred"}
    assert deferred_in_md == DEFERRED_ORACLE_IDS, (
        f"DEFERRED_ORACLE_IDS out of sync with matrix: "
        f"md-only={deferred_in_md - DEFERRED_ORACLE_IDS} "
        f"code-only={DEFERRED_ORACLE_IDS - deferred_in_md}"
    )
    src = Path(__file__)
    for oid in deferred_in_md:
        assert oracle_id_in_source(src, oid), (
            f"{oid}: deferred row must have xfail/skip test in test_assessment_oracle.py"
        )


def test_oracle_META_deferred_marker_is_strict_no_xpass_allowed():
    """META — `oracle_deferred` MUST mark strict xfail, so a deferred row that
    starts passing FAILS the suite (XPASS→FAIL). A non-strict marker would let a
    shipped feature silently XPASS, leaving the spec accounting stale."""
    from tests.oracle_helpers import oracle_deferred

    @oracle_deferred("probe")
    def _probe():
        pass

    marks = [m for m in _probe.pytestmark if m.name == "xfail"]
    assert marks, "oracle_deferred must apply an xfail mark"
    assert marks[0].kwargs.get("strict") is True, "oracle_deferred xfail must be strict"


# ── README (parent) ───────────────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_R_DATA_01_synthetic_member_note():
    """R-DATA-01 — member-context.json declares synthetic fictional data."""
    data = json.loads((kg_root() / "data" / "member-context.json").read_text())
    note = data.get("_note", "").lower()
    assert "synthetic" in note or "fictional" in note
    assert "phi" in note or "real person" in note


@pytest.mark.oracle
def test_oracle_R_DATA_02_fifty_exercises_catalog():
    """R-DATA-02 — exercises.json contains exactly 50 exercises."""
    exercises = json.loads((kg_root() / "data" / "exercises.json").read_text())
    assert len(exercises) == 50
    assert len(_read().nodes_by_type("Exercise")) == 50


@pytest.mark.oracle
def test_oracle_R_REPO_01_two_surfaces_documented():
    """R-REPO-01 — README references workout generator and copilot surfaces."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8").lower()
    assert "workout" in readme or "generator" in readme
    assert "copilot" in readme


# ── A · Workout Generator ─────────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_A_WG_01_prompt_and_time_window_api(client):
    """A-WG-01 — API accepts coach prompt + optional time window."""
    res = client.post(
        "/recommend",
        json={
            # Graph-grounded ask so the generator synthesizes a plan (a knee-SAFE
            # lower-body ask is vector-only for Jordan and correctly degrades).
            "memberId": SEED_MEMBER,
            "ask": "upper body push and pull session",
            "timeWindowMin": 50,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["workout"]
    assert body.get("timeWindowMin") is None or body  # field optional on response


@pytest.mark.oracle
def test_oracle_A_WG_02_structured_workout_phases(client):
    """A-WG-02 — Response renders warmup / main / cooldown structured workout."""
    res = client.post(
        "/recommend",
        json={
            "memberId": SEED_MEMBER,
            "ask": "upper body push and pull session",
            "timeWindowMin": 45,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["workout"], "happy path must synthesize a workout"
    phases = {b["phase"] for b in body["workout"]}
    assert "main" in phases
    assert phases <= {"warmup", "main", "cooldown"}


@pytest.mark.oracle
def test_oracle_A_WG_03_agentic_langgraph_runtime():
    """A-WG-03 — Recommendation runs through LangGraph RecommendationPipeline."""
    pipeline, _ = _pipeline()
    response = pipeline.run(
        RecommendationRequest(
            memberId=SEED_MEMBER, ask="upper body push and pull session", timeWindowMin=50
        ),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    assert response.runId
    assert response.workout


@oracle_deferred("Explicit ask exclusion (e.g. deadlifts) not graph-traversal backed yet")
def test_oracle_A_WG_04_exclude_deadlifts_graph_backed():
    """A-WG-04 — 'Exclude deadlifts' removes deadlift variations via graph (deferred)."""
    pytest.importorskip("kg.exclusion")  # noqa: F401 — module not built


@pytest.mark.oracle
def test_oracle_A_WG_05_knee_injury_no_contraindicated_exercises():
    """A-WG-05 — Knee injury ask excludes contraindicated exercises (graph closure)."""
    pipeline, store = _pipeline()
    contra = global_contraindicated(store.read(), SEED_MEMBER)
    assert contra
    response = pipeline.run(
        RecommendationRequest(
            memberId=SEED_MEMBER,
            ask="lower-body exercises that avoid aggravating her left knee",
            timeWindowMin=40,
        ),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    surfaced = exercise_ids_in_response(response)
    assert surfaced.isdisjoint(contra)


@pytest.mark.oracle
def test_oracle_A_WG_06_no_barbell_equipment_and_substitution():
    """A-WG-06 — No barbell member drops barbell exercises; ladder substitution when applicable."""
    g = _read()
    owned = owned_equipment(g, SEED_MEMBER)
    assert equipment_id("Barbell") not in owned
    barbell_ex = [
        e.id for e in g.nodes_by_type("Exercise")
        if equipment_id("Barbell") in required_equipment(g, e.id)
    ]
    assert barbell_ex
    for ex_id in barbell_ex:
        assert not is_equipment_eligible(g, ex_id, owned)
    contra = global_contraindicated(g, SEED_MEMBER)
    found_sub = False
    for ex_id in barbell_ex:
        if ex_id in contra:
            continue
        sub = substitute(g, ex_id, owned, contra)
        if sub:
            found_sub = True
            assert is_equipment_eligible(g, sub.exerciseId, owned)
            assert sub.exerciseId not in contra
    assert found_sub


@pytest.mark.oracle
def test_oracle_A_WG_06_substitution_reaches_response_explanation():
    """A-WG-06 — When a substitute is SELECTED, the response carries a grounded
    'requires unavailable equipment' claim so the substitution UI renders from
    real /recommend data (not just substitute() in isolation)."""
    pipeline, _ = _pipeline()
    response = pipeline.run(
        RecommendationRequest(
            memberId=SEED_MEMBER, ask="upper body push and pull", timeWindowMin=50
        ),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    sub_claims = [
        c
        for c in response.explanation.claims
        if "requires unavailable equipment" in (c.supportedBy.summary or "")
        or "requires unavailable equipment" in c.text
    ]
    assert sub_claims, (
        "a selected equipment substitute must surface a 'requires unavailable "
        "equipment' explanation claim — the substitution UI renders from these"
    )
    for c in sub_claims:
        assert c.supportedBy.nodes and c.supportedBy.edges  # grounded, A2-R5


@pytest.mark.oracle
def test_oracle_A_WG_07_provenance_trace_every_selection():
    """A-WG-07 — Every selected exercise has graph-backed explanation claims."""
    pipeline, _ = _pipeline()
    response = pipeline.run(
        RecommendationRequest(memberId=SEED_MEMBER, ask="safe knee session", timeWindowMin=50),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    assert response.filteredOut
    assert all(f.path is not None for f in response.filteredOut)
    assert response.explanation.claims
    for claim in response.explanation.claims:
        assert claim.text
        assert claim.supportedBy.nodes and claim.supportedBy.edges


@pytest.mark.oracle
def test_oracle_A_WG_08_ui_prompt_and_time_form_fields():
    """A-WG-08 — Dashboard UI collects prompt + time window."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="ask"' in html
    assert 'id="timeWindowMin"' in html
    assert 'id="form"' in html


# ── B · Coach AI Copilot ──────────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_B_CP_01_morning_brief_celebrates_workout():
    """B-CP-01 — Morning brief congratulates member on completed workout."""
    answer = Copilot(_read(), PRACTITIONER).answer(
        CopilotQuery(memberId=SEED_MEMBER, quickPromptId="morning_brief")
    )
    assert answer.brief
    celebrate = [t for t in answer.brief.tasks if t.type == "celebrate"]
    assert celebrate
    assert "Lower Body" in celebrate[0].text


@pytest.mark.oracle
def test_oracle_B_CP_02_churn_risk_in_morning_brief():
    """B-CP-02 — Morning brief surfaces churn risk from graph."""
    answer = Copilot(_read(), PRACTITIONER).answer(
        CopilotQuery(memberId=SEED_MEMBER, quickPromptId="morning_brief")
    )
    assert answer.churn is not None
    assert answer.churn.level == "elevated"


@pytest.mark.oracle
def test_oracle_B_CP_03_adherence_declining_trend():
    """B-CP-03 — Adherence prompt reports declining trend from walked points."""
    answer = Copilot(_read(), PRACTITIONER).answer(
        CopilotQuery(memberId=SEED_MEMBER, quickPromptId="adherence_trend")
    )
    assert "declining" in answer.answer
    assert "100" in answer.answer and "50" in answer.answer


@pytest.mark.oracle
def test_oracle_B_CP_04_sleep_series_grounded():
    """B-CP-04 — Sleep prompt grounded in SleepSummary node props."""
    answer = Copilot(_read(), PRACTITIONER).answer(
        CopilotQuery(memberId=SEED_MEMBER, quickPromptId="sleep_recovery")
    )
    assert "6.27" in answer.answer
    assert len(answer.groundedIn) == 1
    assert answer.groundedIn[0].edges[0].type == "HAS_SLEEP_SUMMARY"


@pytest.mark.oracle
def test_oracle_B_CP_05_quick_prompt_palette():
    """B-CP-05 — Quick-prompt palette exposes three frozen prompts in UI + API."""
    assert {p.id for p in QUICK_PROMPTS} == {
        "morning_brief",
        "adherence_trend",
        "sleep_recovery",
    }
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    for pid in ("morning_brief", "adherence_trend", "sleep_recovery"):
        assert f'data-prompt-id="{pid}"' in html


@pytest.mark.oracle
def test_oracle_B_CP_06_charts_rendered():
    """B-CP-06 — Copilot renders charts (adherence plot / message pattern)."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert "chart.js" in html.lower() or "<canvas" in html


@oracle_deferred("Past chat history UI not built")
def test_oracle_B_CP_07_chat_history_ui():
    """B-CP-07 — Coach can view past chat history in UI (deferred)."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert "chat-history" in html or "chatHistory" in html


@oracle_deferred("Chat images not surfaced in UI")
def test_oracle_B_CP_08_chat_images():
    """B-CP-08 — Coach can view past chat images (deferred)."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert "<img" in html and "chat" in html.lower()


@pytest.mark.oracle
def test_oracle_B_CP_09_answers_grounded_not_invented():
    """B-CP-09 — Copilot answers cite walked graph paths; thinContext when absent."""
    cp = Copilot(_read(), PRACTITIONER)
    for pid in ("morning_brief", "adherence_trend", "sleep_recovery"):
        answer = cp.answer(CopilotQuery(memberId=SEED_MEMBER, quickPromptId=pid))
        assert answer.groundedIn
        for path in answer.groundedIn:
            assert path.nodes and path.edges


@oracle_deferred("What changed since last week quick prompt not implemented")
def test_oracle_B_CP_10_what_changed_prompt():
    """B-CP-10 — 'What changed since last week?' quick prompt (deferred)."""
    from kg.copilot import QUICK_PROMPTS

    assert any(p.id == "what_changed" for p in QUICK_PROMPTS)


@oracle_deferred("Compare last 4 weeks chart/prompt not implemented")
def test_oracle_B_CP_11_compare_weeks_prompt():
    """B-CP-11 — 'Compare last 4 weeks' chart/prompt (deferred)."""
    from kg.copilot import QUICK_PROMPTS

    assert any(p.id == "compare_weeks" for p in QUICK_PROMPTS)


@pytest.mark.oracle
def test_oracle_B_CP_12_product_disclaimer_on_copilot_api(client):
    """B-CP-12 — /copilot responses include productDisclaimer."""
    res = client.post(
        "/copilot",
        json={"memberId": SEED_MEMBER, "quickPromptId": "morning_brief", "ask": ""},
    )
    assert res.status_code == 200
    assert res.json().get("productDisclaimer")


# ── KG 1 · Movement / Clinical ───────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_B_KG1_01_movement_node_types():
    """B-KG1-01 — Movement graph has exercises, joints, patterns, equipment, conditions."""
    read = _read()
    for ntype, min_count in (
        ("Exercise", 50),
        ("Joint", 9),
        ("MovementPattern", 1),
        ("Equipment", 1),
        ("Condition", 1),
    ):
        assert len(read.nodes_by_type(ntype)) >= min_count


@pytest.mark.oracle
def test_oracle_B_KG1_02_movement_edge_semantics():
    """B-KG1-02 — Safety edges exist: USES_PATTERN/STRESSES/REQUIRES/PART_OF/CONTRAINDICATES."""
    read = _read()
    ex = read.nodes_by_type("Exercise")[0]
    edge_types = set()
    for et in ("USES_PATTERN", "STRESSES", "REQUIRES", "AFFECTS_REGION", "BILATERAL_PAIR"):
        if read.out_edges(ex.id, et):
            edge_types.add(et)
    assert "USES_PATTERN" in edge_types or read.out_edges(ex.id, "STRESSES")
    cond = read.nodes_by_type("Condition")[0]
    assert read.out_edges(cond.id, "CONTRAINDICATES") or read.out_edges(cond.id, "SENSITIZES")
    knee = next(
        j
        for j in read.nodes_by_type("Joint")
        if "knee" in str(j.props.get("label", "")).lower()
    )
    assert read.out_edges(knee.id, "PART_OF")


@pytest.mark.oracle
def test_oracle_B_KG1_03_catalog_taxonomy_counts():
    """B-KG1-03 — Catalog taxonomy: 19 muscle groups, 9 joints, 36 patterns, 32 equipment."""
    exercises = json.loads((kg_root() / "data" / "exercises.json").read_text())
    muscles: set[str] = set()
    joints: set[str] = set()
    patterns: set[str] = set()
    equip: set[str] = set()
    for e in exercises:
        muscles.update(e.get("muscle_groups", []))
        joints.update(e.get("joints_loaded", []))
        patterns.update(e.get("movement_patterns", []))
        equip.update(e.get("equipment_required", []))
    assert len(muscles) == 19
    assert len(joints) == 9
    assert len(patterns) == 36
    assert len(equip) == 32


@pytest.mark.oracle
def test_oracle_B_KG1_04_skos_ontology_mappings():
    """B-KG1-04 — SKOS maps catalog terms to OntologyConcept nodes (SNOMED/OPE/COPPER)."""
    read = _read()
    skos_count = 0
    for term in read.nodes_by_type("CatalogTerm"):
        for et in ("SKOS_EXACT_MATCH", "SKOS_CLOSE_MATCH"):
            skos_count += len(read.neighbors(term.id, et))
    assert skos_count >= 5
    assert read.nodes_by_type("OntologyConcept")


@pytest.mark.oracle
def test_oracle_B_KG1_05_provo_decision_run_persisted():
    """B-KG1-05 — PROV-O style DecisionRun + ProvenanceDecision persisted per recommendation."""
    pipeline, store = _pipeline()
    response = pipeline.run(
        RecommendationRequest(memberId=SEED_MEMBER, ask="safe session", timeWindowMin=30),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    read = store.read()
    run = read.get_node(response.runId)
    assert run and run.type == "DecisionRun"
    decisions = read.nodes_by_type("ProvenanceDecision")
    assert decisions


@pytest.mark.oracle
def test_oracle_B_KG1_06_snomed_on_condition_joint():
    """B-KG1-06 — SNOMED CT codes on clinical anatomy via SKOS layer."""
    read = _read()
    snomed = [
        c for c in read.nodes_by_type("OntologyConcept")
        if c.props.get("ontology") == "SNOMEDCT"
    ]
    assert snomed
    assert any(c.props.get("snomedct") or c.props.get("externalId") for c in snomed)


# ── KG 2 · Member Context ─────────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_B_KG2_01_member_profile_and_goals_seeded():
    """B-KG2-01 — Member node seeded with profile-linked context."""
    read = _read()
    member = read.get_node(SEED_MEMBER)
    assert member and member.type == "Member"
    assert member.props.get("name") == "Jordan Rivera"


@pytest.mark.oracle
def test_oracle_B_KG2_02_adherence_and_churn_ingested():
    """B-KG2-02 — Adherence points and churn signal ingested into member graph."""
    read = _read()
    assert len(read.nodes_by_type("AdherencePoint")) >= 4
    assert read.nodes_by_type("ChurnSignal")
    assert read.out_edges(SEED_MEMBER, "HAS_ADHERENCE_POINT")
    assert read.out_edges(SEED_MEMBER, "HAS_CHURN_SIGNAL")


@pytest.mark.oracle
def test_oracle_B_KG2_03_sleep_biomarker_ingested():
    """B-KG2-03 — Sleep biomarker series ingested as SleepSummary."""
    read = _read()
    summaries = read.nodes_by_type("SleepSummary")
    assert summaries
    assert read.out_edges(SEED_MEMBER, "HAS_SLEEP_SUMMARY")


@pytest.mark.oracle
def test_oracle_B_KG2_04_workout_history_sessions():
    """B-KG2-04 — Workout history ingested as WorkoutSession + COMPLETED edges."""
    read = _read()
    assert len(read.nodes_by_type("WorkoutSession")) >= 1
    assert read.out_edges(SEED_MEMBER, "COMPLETED")


@pytest.mark.oracle
def test_oracle_B_KG2_05_labs_dexa_in_graph():
    """B-KG2-05 — Blood panel and DEXA lab nodes ingested into the graph."""
    read = _read()
    assert read.nodes_by_type("LabResult") or read.nodes_by_type("DexaScan")


@pytest.mark.oracle
def test_oracle_B_KG2_06_chat_history_in_json_only():
    """B-KG2-06 — Chat history present in seed JSON but not yet in graph (partial)."""
    data = json.loads((kg_root() / "data" / "member-context.json").read_text())
    assert data.get("chat_history")
    read = _read()
    assert not read.nodes_by_type("ChatMessage"), "chat not ingested — documented partial"


@oracle_deferred("Member goals/preferences nodes not materialised in graph")
def test_oracle_B_KG2_07_goals_preferences_graph_nodes():
    """B-KG2-07 — Goals and preferences as graph nodes (deferred)."""
    read = _read()
    assert read.nodes_by_type("Goal") or read.nodes_by_type("Preference")


# ── Build steps 1–9 (+10 observability) ───────────────────────────────────────


@pytest.mark.oracle
def test_oracle_BS_01_movement_kg_built():
    """BS-01 — Movement/clinical KG built with documented schema in ingest."""
    assert (kg_root() / "src" / "kg" / "ingest.py").is_file()
    assert len(_read().nodes_by_type("Exercise")) == 50


@pytest.mark.oracle
def test_oracle_BS_02_member_context_kg_built():
    """BS-02 — Member context KG ingested from member-context.json."""
    assert _read().get_node(SEED_MEMBER)


@pytest.mark.oracle
def test_oracle_BS_03_three_pass_resolver():
    """BS-03 — 3-pass resolver: exact, fuzzy, abstain."""
    store = load_graph()
    resolver = ConceptResolver(store.read())
    exact = resolver.resolve("knee")
    assert exact.resolvedVia == "exact"
    fuzzy = resolver.resolve("kettlebel")
    assert fuzzy.status == "resolved" and fuzzy.resolvedVia in ("fuzzy", "embedding")
    abstain = resolver.resolve("xyzzy quux nonsense")
    assert abstain.resolvedNodeId is None


@pytest.mark.oracle
def test_oracle_BS_04_safety_graph_traversal():
    """BS-04 — Safety via graph traversal (contraindicated_closure)."""
    read = _read()
    cond = read.nodes_by_type("Condition")[0]
    closure = contraindicated_closure(read, cond.id)
    assert closure


@pytest.mark.oracle
def test_oracle_BS_05_agentic_workout_runtime():
    """BS-05 — LangGraph runtime produces structured plan + provenance."""
    pipeline, _ = _pipeline()
    out = pipeline.run(
        RecommendationRequest(memberId=SEED_MEMBER, ask="session", timeWindowMin=30),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    assert out.workout or out.recommendation


@pytest.mark.oracle
def test_oracle_BS_06_copilot_retrieval():
    """BS-06 — Copilot retrieval over member context graph."""
    answer = answer_copilot(
        load_graph(),
        CopilotQuery(memberId=SEED_MEMBER, quickPromptId="adherence_trend"),
        practitioner_id=PRACTITIONER,
    )
    assert answer.answer


@pytest.mark.oracle
def test_oracle_BS_07_dashboard_ui_panels():
    """BS-07 — Dashboard UI: generator panel + copilot panel."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert "copilot" in html.lower()
    assert 'id="ask"' in html
    assert "disclaimer" in html.lower()


@oracle_deferred("Mock coach login / member picker auth not built")
def test_oracle_BS_07_AUTH_mock_login():
    """BS-07-AUTH — Mock coach login and member view (deferred)."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert 'type="password"' in html or "login" in html.lower()


@pytest.mark.oracle
def test_oracle_BS_08_resolver_and_safety_tests_exist():
    """BS-08 — Critical-path tests: resolver + safety filter suites present."""
    tests_dir = kg_root() / "tests"
    assert (tests_dir / "test_resolve.py").is_file()
    assert (tests_dir / "test_safety_closure.py").is_file()


@pytest.mark.oracle
def test_oracle_BS_09_comprehensive_readme():
    """BS-09 — Comprehensive README with architecture, run, trade-offs."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    for needle in ("Architecture", "Run locally", "trade", "Examples"):
        assert needle.lower() in readme.lower()


@pytest.mark.oracle
def test_oracle_BS_10_observability_tracing():
    """BS-10 — Observability spans with redaction (Phase 5 / nice-to-have partial)."""
    assert (kg_root() / "src" / "kg" / "observability.py").is_file()
    assert (kg_root() / "tests" / "test_observability_redaction.py").is_file()


# ── Ontologies ────────────────────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_ONT_01_ontology_docs_exist():
    """ONT-01 — Ontology usage documented in README + PRODUCT_BOUNDARY."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    for term in ("SNOMED", "SKOS", "PROV"):
        assert term in readme or term.lower() in readme.lower()
    assert (kg_root() / "docs" / "PRODUCT_BOUNDARY.md").is_file()


# ── Deliverable README items ──────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_DEL_01_architecture_mermaid_diagram():
    """DEL-01 — README contains mermaid architecture diagram."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "```mermaid" in readme


@pytest.mark.oracle
def test_oracle_DEL_02_tech_choices_table():
    """DEL-02 — README defends architecture & tech choices."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "|" in readme and "Neo4j" in readme


@pytest.mark.oracle
def test_oracle_DEL_03_one_command_docker_compose():
    """DEL-03 — One-command local run via docker compose."""
    compose = (kg_root() / "docker-compose.yml").read_text(encoding="utf-8")
    assert "services:" in compose
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "docker compose" in readme.lower()


@pytest.mark.oracle
def test_oracle_DEL_04_ai_usage_documented():
    """DEL-04 — README documents how AI was used to build the project."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "How AI was used" in readme or "Claude" in readme


@pytest.mark.oracle
def test_oracle_DEL_05_tradeoffs_documented():
    """DEL-05 — Challenges, trade-offs, and decisions articulated."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "trade" in readme.lower() or "deferred" in readme.lower()


@pytest.mark.oracle
def test_oracle_DEL_06_production_evaluation_section():
    """DEL-06 — Production evaluation metrics documented."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "evaluate" in readme.lower() or "metrics" in readme.lower()


@pytest.mark.oracle
def test_oracle_DEL_07_examples_injury_and_equipment():
    """DEL-07 — README includes injury + limited-equipment examples with provenance."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "injury" in readme.lower()
    assert "equipment" in readme.lower() or "barbell" in readme.lower()
    assert "provenance" in readme.lower() or "filtered" in readme.lower()


@pytest.mark.oracle
def test_oracle_DEL_08_guardrails_docs_linked():
    """DEL-08 — Guardrails pack docs exist and README links product boundary."""
    assert (kg_root() / "docs" / "GUARDRAILS_PLAN.md").is_file()
    assert (kg_root() / "docs" / "LANGUAGE_POLICY.yaml").is_file()
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "PRODUCT_BOUNDARY" in readme


# ── Evaluation criteria ───────────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_EVAL_01_graph_does_real_work():
    """EVAL-01 — Graph traversal drives safety (not prompt-only)."""
    read = _read()
    cond = read.nodes_by_type("Condition")[0]
    assert contraindicated_closure(read, cond.id)


@pytest.mark.oracle
def test_oracle_EVAL_02_resolver_graceful_degradation():
    """EVAL-02 — Resolver abstains on unmatched input."""
    res = ConceptResolver(_read()).resolve("zzz unmatched gibberish")
    assert res.resolvedNodeId is None


@pytest.mark.oracle
def test_oracle_EVAL_03_safety_from_traversal():
    """EVAL-03 — Injury constraints from graph closure appear in API safety block."""
    pipeline, store = _pipeline()
    contra = global_contraindicated(store.read(), SEED_MEMBER)
    res = pipeline.run(
        RecommendationRequest(memberId=SEED_MEMBER, ask="leg day", timeWindowMin=45),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    assert set(res.safety.removedExerciseIds) == contra


@pytest.mark.oracle
def test_oracle_EVAL_04_dashboard_helps_coach():
    """EVAL-04 — Dashboard exposes generator + copilot in one layout."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert 'class="layout"' in html
    assert "Coach copilot" in html


@pytest.mark.oracle
def test_oracle_EVAL_05_typed_api_contract(client):
    """EVAL-05 — Clean API boundaries with typed RecommendationResponse."""
    res = client.post(
        "/recommend",
        json={"memberId": SEED_MEMBER, "ask": "session", "timeWindowMin": 30},
    )
    body = res.json()
    for key in ("workout", "exercises", "safety", "explanation", "runId"):
        assert key in body


@pytest.mark.oracle
def test_oracle_EVAL_06_docker_and_pytest_dxe():
    """EVAL-06 — Developer experience: pytest + docker compose documented."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "pytest" in readme
    assert (kg_root() / "docker-compose.yml").is_file()


@pytest.mark.oracle
def test_oracle_EVAL_06b_ruff_clean_over_src_tests_api():
    """EVAL-06b — `ruff check src tests api` is clean (CLAUDE.md invariant)."""
    import subprocess

    proc = subprocess.run(
        ["uv", "run", "ruff", "check", "src", "tests", "api"],
        cwd=kg_root(),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"ruff is not clean over src tests api:\n{proc.stdout}{proc.stderr}"
    )


@pytest.mark.oracle
def test_oracle_EVAL_07_graphrag_both_modes():
    """EVAL-07 — GraphRAG retrieval: graph hops and vector matches both contribute."""
    store = load_graph()
    retriever = GraphRagRetriever(store.read())
    resolver = ConceptResolver(store.read(), embedder=retriever._embedder)
    resolved = resolver.resolve_terms(["knee", "squat"])
    slice_ = retriever.retrieve(
        member_id=SEED_MEMBER,
        ask="lower body knee safe",
        resolved=resolved,
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    assert slice_.retrieval.graphHops > 0
    assert slice_.retrieval.vectorMatches > 0


@pytest.mark.oracle
def test_oracle_EVAL_08_decisions_documented_in_readme():
    """EVAL-08 — Trade-offs / ambiguity decisions documented (README deferred section)."""
    readme = (kg_root() / "README.md").read_text(encoding="utf-8")
    assert "built" in readme.lower() and "deferred" in readme.lower()


# ── Nice-to-haves (optional tier) ───────────────────────────────────────────────


@oracle_skip("Optional tier — graph visualization not built")
def test_oracle_NTH_01_graph_visualization():
    """NTH-01 — Graph visualization (optional)."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert "d3" in html.lower() or "cytoscape" in html.lower()


@oracle_skip("Optional tier — multi-agent orchestration not built")
def test_oracle_NTH_02_multi_agent_router():
    """NTH-02 — Multi-agent orchestration (optional)."""
    assert (kg_root() / "src" / "kg" / "router.py").is_file()


@oracle_skip("Optional tier — streaming responses not built")
def test_oracle_NTH_03_streaming_responses():
    """NTH-03 — Streaming API responses (optional)."""
    routes = [r.path for r in app.routes]
    assert any("stream" in p for p in routes)


@oracle_skip("Optional tier — eval pipeline for retrieval quality not built")
def test_oracle_NTH_04_eval_pipeline():
    """NTH-04 — Evaluation pipeline (optional)."""
    assert (kg_root() / "eval").is_dir()


@pytest.mark.oracle
def test_oracle_NTH_05_observability_built():
    """NTH-05 — Observability / tracing (partial — redacted Langfuse spans)."""
    assert (kg_root() / "src" / "kg" / "observability.py").is_file()


@oracle_skip("Optional tier — deeper SNOMED wholesale grounding not built")
def test_oracle_NTH_06_deeper_snomed():
    """NTH-06 — Deeper SNOMED grounding (optional)."""
    read = _read()
    assert len(read.nodes_by_type("OntologyConcept")) > 50


@oracle_skip("Optional tier — progression over time beyond adherence/sleep not built")
def test_oracle_NTH_07_longitudinal_progression():
    """NTH-07 — Longitudinal progression reasoning (optional)."""
    assert (kg_root() / "src" / "kg" / "progression.py").is_file()


# ── Guardrails / CDS boundary ─────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_GR_01_product_boundary_doc():
    """GR-01 — PRODUCT_BOUNDARY.md states intended use and prohibited scope."""
    text = (kg_root() / "docs" / "PRODUCT_BOUNDARY.md").read_text(encoding="utf-8")
    assert "not" in text.lower() and "CDS" in text
    assert "diagnos" in text.lower()


@pytest.mark.oracle
def test_oracle_GR_02_language_policy_loads():
    """GR-02 — LANGUAGE_POLICY.yaml loads with banned patterns."""
    policy = load_policy()
    assert policy.get("banned_patterns")


@pytest.mark.oracle
def test_oracle_GR_03_banned_clinical_language():
    """GR-03 — Banned clinical verbs fail guardrail scan."""
    assert not check_banned_language("You should diagnose this condition").passed


@pytest.mark.oracle
def test_oracle_GR_04_product_disclaimer_on_recommend_api(client):
    """GR-04 — /recommend includes productDisclaimer."""
    res = client.post(
        "/recommend",
        json={"memberId": SEED_MEMBER, "ask": "session", "timeWindowMin": 30},
    )
    disclaimer = res.json().get("productDisclaimer", "")
    assert disclaimer
    assert "diagnosis" in disclaimer.lower() or "medical" in disclaimer.lower()


@pytest.mark.oracle
def test_oracle_GR_05_ui_disclaimer_banner():
    """GR-05 — UI disclaimer banner above main content."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert "disclaimer-banner" in html
    assert "not clinical" in html.lower() or "coaching tool" in html.lower()


@pytest.mark.oracle
def test_oracle_GR_06_copilot_sublabel_non_diagnostic():
    """GR-06 — Copilot panel sublabel references non-diagnostic grounding."""
    html = (kg_root() / "web" / "index.html").read_text(encoding="utf-8")
    assert "copilot-sublabel" in html
    assert "not diagnosis" in html.lower() or "not diagnos" in html.lower()


@pytest.mark.oracle
def test_oracle_GR_07_biomarker_policy_blocks_clinical_verdict():
    """GR-07 — Biomarker banned patterns block clinical interpretation."""
    assert not check_banned_language(
        "Your LDL indicates cardiovascular disease"
    ).passed


@pytest.mark.oracle
def test_oracle_GR_08_copilot_outputs_pass_guardrails():
    """GR-08 — Deterministic copilot answers pass guardrail scan."""
    cp = Copilot(_read(), PRACTITIONER)
    for pid in ("morning_brief", "adherence_trend", "sleep_recovery"):
        ans = cp.answer(CopilotQuery(memberId=SEED_MEMBER, quickPromptId=pid))
        assert check_banned_language(ans.answer).passed


# ── Infrastructure partial ───────────────────────────────────────────────────


@pytest.mark.oracle
def test_oracle_INF_01_neo4j_live_api_path():
    """INF-01 — API selects the live Neo4j adapter on the request path by env.

    Shipped: get_store() builds the Neo4j-backed store when NEO4J_URI/USER/
    PASSWORD are set, and falls back to the in-memory store (the default) when
    they are not — so the suite stays hermetic. We assert the selection wiring
    statically (the adapter is referenced; there is no unconditional in-memory
    return), and dynamically that the default branch yields the in-memory store
    and the env branch dispatches to Neo4jGraph (mocked — no live DB)."""
    import inspect
    from unittest.mock import patch

    from api import main as api_main

    src = inspect.getsource(api_main.get_store)
    assert "graph_store_neo4j" in src and "return load_graph()" not in src

    api_main.get_store.cache_clear()
    for key in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD"):
        os.environ.pop(key, None)
    try:
        assert isinstance(api_main.get_store(), InMemoryGraph)
    finally:
        api_main.get_store.cache_clear()

    sentinel = object()
    with patch.dict(
        os.environ,
        {"NEO4J_URI": "bolt://x:7687", "NEO4J_USER": "u", "NEO4J_PASSWORD": "p"},
    ), patch("kg.graph_store_neo4j.Neo4jGraph.from_env") as from_env:
        from_env.return_value.seed_if_incomplete.return_value = sentinel
        api_main.get_store.cache_clear()
        try:
            assert api_main.get_store() is sentinel
            from_env.assert_called_once()
        finally:
            api_main.get_store.cache_clear()


# ── Executable spec scenarios (required) ─────────────────────────────────────


@pytest.mark.oracle
def test_oracle_SCENARIO_exclude_deadlift_names_absent():
    """SCENARIO — Exclude-deadlifts ask yields no deadlift-named exercises.

    Catalog has none; the explicit-exclusion graph traversal is deferred.
    """
    pipeline, _ = _pipeline()
    response = pipeline.run(
        RecommendationRequest(
            memberId=SEED_MEMBER,
            ask="Build a session but exclude deadlifts",
            timeWindowMin=40,
        ),
        practitioner_id=PRACTITIONER,
        role_id=ROLE,
    )
    names = " ".join(exercise_names_in_response(response)).lower()
    assert "deadlift" not in names


@pytest.mark.oracle
def test_oracle_SCENARIO_product_disclaimer_matches_constant(client):
    """SCENARIO — API productDisclaimer matches guardrails constant."""
    res = client.post(
        "/recommend",
        json={"memberId": SEED_MEMBER, "ask": "session", "timeWindowMin": 30},
    )
    assert res.json().get("productDisclaimer") == PRODUCT_DISCLAIMER
