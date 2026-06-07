"""Ingestion — seed data (exercises.json + data/members/*.json) into the graph.

Loads the two source datasets through the `WriteGraph` handle ONLY (PoLP: only
ingestion + provenance persistence ever hold a writer) and materialises the two
logical subgraphs:

  * movement_clinical — Exercise / Joint / BodyRegion / MovementPattern / Condition
    nodes and the safety-relevant edges between them.
  * member_context    — the Member node and its HAS_CONDITION links into the
    clinical subgraph (a member injury IS a Condition).

Derived edges (the closure in `kg.safety` traverses exactly these):

  Exercise -USES_PATTERN-> MovementPattern   (from movement_patterns)
  Exercise -STRESSES-> Joint                 (from joints_loaded)
  Exercise -AFFECTS_REGION-> BodyRegion      (joints_loaded -> their body region)
  Exercise -BILATERAL_PAIR-> Exercise        (from bilateral_pair_id, made symmetric)
  Joint    -PART_OF-> BodyRegion             (anatomy hierarchy)
  Condition-CONTRAINDICATES-> MovementPattern  (clinical rule, by sensitized joint)
  Condition-SENSITIZES-> Joint               (the injured joint)
  Member   -HAS_CONDITION-> Condition

All construction is deterministic: ids are derived by slugging the source label,
so re-ingesting the same data yields the same graph. No LLM, no network.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from kg.graph_store import InMemoryGraph, WriteGraph
from kg.models import GraphEdge, GraphNode

# ── Default dataset locations (repo `data/` dir, two levels up from this file) ──
_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
EXERCISES_PATH = _DATA_DIR / "exercises.json"
MEMBERS_DIR = _DATA_DIR / "members"

# ── DEMO caseload: the dashboard's server-bound session coach (api.main.
# SESSION_PRACTITIONER_ID) SERVES every seeded member so the member switcher
# works. Each member ALSO keeps its own assigned coach (for display); the
# session coach is the authorization principal the dashboard binds. A member NOT
# wired to this caseload still 403s. The Practitioner node id is derived from
# this coach_id via practitioner_id() (def below) and MUST equal api/main.py
# SESSION_PRACTITIONER_ID.
SESSION_COACH_ID = "coach_01J8F3KH2NP8R0VWXY3Z4Q"  # canonical seed coach


# ── Anatomy: which BodyRegion each Joint is PART_OF ───────────────────────────
# Deterministic, hand-curated map over the 9 joints present in the dataset.
_JOINT_REGION: dict[str, str] = {
    "knee": "lower body",
    "ankle": "lower body",
    "hip": "lower body",
    "shoulder": "upper body",
    "elbow": "upper body",
    "wrist": "upper body",
    "cervical spine": "spine",
    "thoracic spine": "spine",
    "lumbar spine": "spine",
}


# ── Clinical rules: given a sensitized Joint, which MovementPatterns are unsafe ─
# Deterministic contraindication table (the v1-core stand-in for a SNOMED-grounded
# ContraindicationRule layer). Keyed by the injured/sensitized joint label. Knee
# rules mirror the seed injury notes: "avoid deep knee flexion under load and
# plyometrics" → squat/split-squat/lunge/step-up + plyometric.
_JOINT_CONTRAINDICATED_PATTERNS: dict[str, set[str]] = {
    "knee": {
        "lower push - squat",
        "lower push - split squat",
        "lower push - lunge",
        "lower push - step-up",
        "cardio - plyometric",
    },
    "shoulder": {
        "upper push - vertical",
        "upper push - horizontal",
    },
    "lumbar spine": {
        "lower pull - hip lift",
        "core - rotation",
    },
}


# Seed briefs use a 4-point colloquial churn scale; the frozen seam
# (a2-wireframe.ts:229 ChurnRisk.level) is 3-point. Map at ingest so the graph
# stores only seam-canonical levels. "moderate" escalates to "elevated" — never
# round a member's churn risk down.
_CHURN_LEVEL = {"low": "low", "moderate": "elevated", "elevated": "elevated", "high": "high"}


# ── A2-R16 · Ontology / SKOS grounding ────────────────────────────────────────
# Deterministic, hand-curated SKOS alignment of catalog terms to canonical
# OntologyConcepts. NO LLM, NO network — a fixed lookup table that materialises
# the ontology-alignment layer of the movement_clinical subgraph:
#
#   CatalogTerm -SKOS_EXACT_MATCH|SKOS_CLOSE_MATCH-> OntologyConcept
#   Exercise    -ALIGNED_TO->                         OntologyConcept
#
# Mirrors the FROZEN TYPED SEAM SkosMapping / Ontology (a2-wireframe.ts §4):
#   ontology  ∈ {SNOMEDCT, OPE, COPPER}
#   predicate ∈ {exact, close}  ->  skos:exactMatch / skos:closeMatch
#   externalId — SNOMED CT code / OPE / COPPER class identifier (carried in props)
#
# `kind` ties the catalog term back to a graph node type so ALIGNED_TO can be
# derived deterministically: a movement_pattern term aligns every Exercise that
# USES_PATTERN it; an equipment term aligns every Exercise that REQUIRES it.
ONTOLOGY_MAPPINGS: tuple[dict[str, str], ...] = (
    {
        # Knee joint structure -> SNOMED CT (matches the seed injury's
        # snomedct_hint: "knee joint structures in SNOMED CT").
        "term": "knee",
        "kind": "joint",
        "ontology": "SNOMEDCT",
        "externalId": "72696002",  # Knee joint structure (body structure)
        "predicate": "exact",
        "conceptLabel": "Knee joint structure",
    },
    {
        # Patellofemoral pain syndrome -> SNOMED CT (the seed condition itself).
        "term": "patellofemoral pain",
        "kind": "condition",
        "ontology": "SNOMEDCT",
        "externalId": "60927009",  # Patellofemoral pain syndrome (disorder)
        "predicate": "close",
        "conceptLabel": "Patellofemoral pain syndrome",
    },
    {
        # Kettlebell equipment -> OPE (Ontology of Physical Exercise) class.
        "term": "kettlebell",
        "kind": "equipment",
        "ontology": "OPE",
        "externalId": "OPE:Kettlebell",
        "predicate": "exact",
        "conceptLabel": "Kettlebell",
    },
    {
        # Squat movement pattern -> OPE exercise class.
        "term": "lower push - squat",
        "kind": "movement_pattern",
        "ontology": "OPE",
        "externalId": "OPE:SquatPattern",
        "predicate": "close",
        "conceptLabel": "Squat movement pattern",
    },
    {
        # Lunge movement pattern -> COPPER class.
        "term": "lower push - lunge",
        "kind": "movement_pattern",
        "ontology": "COPPER",
        "externalId": "COPPER:LungePattern",
        "predicate": "close",
        "conceptLabel": "Lunge movement pattern",
    },
    {
        # Barbell equipment -> OPE class.
        "term": "barbell",
        "kind": "equipment",
        "ontology": "OPE",
        "externalId": "OPE:Barbell",
        "predicate": "exact",
        "conceptLabel": "Barbell",
    },
)

# TS predicate -> SKOS edge type (a2-wireframe.ts §1 MovementEdgeType).
_PREDICATE_EDGE: dict[str, str] = {
    "exact": "SKOS_EXACT_MATCH",
    "close": "SKOS_CLOSE_MATCH",
}


# ── A2-R20 · Labs / biomarkers — DESCRIPTIVE band reference (NOT clinical) ────
# These are TYPICAL-RANGE labels for calm, coach-framed description ("within the
# typical range" / "below the typical range — worth discussing with your coach").
# They are NOT diagnostic thresholds and carry NO clinical interpretation — the
# COACH is the interpreter. Each blood-panel / DEXA marker maps to:
#   (json_key, display name, unit, (low, high) typical band | None)
# A None band = describe the value only, no in/out-of-range statement.
# Ranges are inclusive; a value == bound reads as "within". Stored on the node as
# `ref_low` / `ref_high` so the surface reads bands from walked props, not code.
_BLOOD_PANEL_MARKERS: tuple[tuple[str, str, str, tuple[float, float] | None], ...] = (
    ("ldl_mg_dl", "LDL cholesterol", "mg/dL", (0.0, 100.0)),
    ("hdl_mg_dl", "HDL cholesterol", "mg/dL", (40.0, 200.0)),
    ("triglycerides_mg_dl", "Triglycerides", "mg/dL", (0.0, 150.0)),
    ("hba1c_pct", "HbA1c", "%", (0.0, 5.7)),
    ("vitamin_d_ng_ml", "Vitamin D", "ng/mL", (30.0, 100.0)),
    ("ferritin_ng_ml", "Ferritin", "ng/mL", (30.0, 400.0)),
    ("crp_mg_l", "CRP", "mg/L", (0.0, 3.0)),
)
_DEXA_MARKERS: tuple[tuple[str, str, str, tuple[float, float] | None], ...] = (
    ("body_fat_pct", "Body fat", "%", None),
    ("lean_mass_kg", "Lean mass", "kg", None),
    ("fat_mass_kg", "Fat mass", "kg", None),
    ("bone_density_z_score", "Bone density (Z-score)", "", (-2.0, 4.0)),
    ("visceral_fat_cm2", "Visceral fat", "cm^2", (0.0, 100.0)),
)


def _slug(text: str) -> str:
    """Stable slug for deriving node ids from labels (deterministic)."""
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def catalog_term_id(term: str) -> str:
    return f"term_{_slug(term)}"


def ontology_concept_id(ontology: str, external_id: str) -> str:
    return f"onto_{_slug(ontology)}_{_slug(external_id)}"


def joint_id(label: str) -> str:
    return f"joint_{_slug(label)}"


def region_id(label: str) -> str:
    return f"region_{_slug(label)}"


def pattern_id(label: str) -> str:
    return f"mp_{_slug(label)}"


def condition_id(raw_id: str) -> str:
    """Condition id derived from the injury's source id (e.g. inj_knee_left)."""
    return f"cond_{_slug(raw_id)}"


def equipment_id(label: str) -> str:
    """Equipment node id from its label (e.g. 'Barbell' -> 'equip_barbell').

    Resistance-band weight/type variants ('Resistance Band - Light/Loop/With
    Handles') fold onto ONE family node so a member's owned band unlocks band
    exercises regardless of the labelled sub-type (the resistance level doesn't
    change movement eligibility). Applied to both member-owned and exercise-
    required labels at ingest, so the eligibility set-relation still holds.
    """
    canon = label.strip()
    if canon.lower().startswith("resistance band"):
        canon = "Resistance Band"
    return f"equip_{_slug(canon)}"


# ── feature_6 / A2-R19 · Coach-copilot longitudinal node ids (member-scoped) ──
def adherence_point_id(member_id: str, week_of: str) -> str:
    return f"adh_{_slug(member_id)}_{_slug(week_of)}"


def sleep_summary_id(member_id: str) -> str:
    return f"sleep_{_slug(member_id)}"


def workout_session_id(member_id: str, date: str) -> str:
    return f"wkt_{_slug(member_id)}_{_slug(date)}"


def churn_signal_id(member_id: str) -> str:
    return f"churn_{_slug(member_id)}"


def medication_id(member_id: str, raw_id: str) -> str:
    """Medication node id from the member + the medication's source id."""
    return f"med_{_slug(member_id)}_{_slug(raw_id)}"


def biomarker_id(member_id: str, marker: str) -> str:
    """Biomarker node id from the member + the marker key (e.g. 'resting_hr')."""
    return f"bio_{_slug(member_id)}_{_slug(marker)}"


def lab_result_id(member_id: str, marker: str) -> str:
    """LabResult node id from the member + the marker key (e.g. 'ldl')."""
    return f"lab_{_slug(member_id)}_{_slug(marker)}"


def practitioner_id(coach_id: str) -> str:
    """Practitioner node id from the member's coach_id (e.g. 'coach_01J8F3KH2NP8R0VWXY3Z4Q')."""
    return f"prac_{_slug(coach_id)}"


def _ensure_node(
    w: WriteGraph, seen: set[str], node_id: str, ntype: str, graph: str, **props
) -> None:
    """Idempotently upsert a node once per ingest run."""
    if node_id in seen:
        return
    w.add_node(GraphNode(id=node_id, graph=graph, type=ntype, props=props))
    seen.add(node_id)


def _edge(w: WriteGraph, src: str, dst: str, etype: str) -> None:
    w.add_edge(GraphEdge.model_validate({"from": src, "to": dst, "type": etype}))


def ingest_exercises(w: WriteGraph, exercises: list[dict], seen: set[str]) -> None:
    """Materialise the movement_clinical subgraph from the exercise catalog."""
    # First pass: anatomy (Joint + BodyRegion + PART_OF) for every loaded joint,
    # so STRESSES/AFFECTS_REGION targets always exist.
    for ex in exercises:
        for j in ex.get("joints_loaded", []):
            jid = joint_id(j)
            _ensure_node(w, seen, jid, "Joint", "movement_clinical", label=j)
            region = _JOINT_REGION.get(j)
            if region is not None:
                rid = region_id(region)
                _ensure_node(
                    w, seen, rid, "BodyRegion", "movement_clinical", label=region
                )
                # PART_OF is per-joint anatomy; emit once (idempotent via seen-keys).
                part_of_key = f"_partof::{jid}->{rid}"
                if part_of_key not in seen:
                    _edge(w, jid, rid, "PART_OF")
                    seen.add(part_of_key)

    # Second pass: exercises + their movement/joint/region wiring + bilateral pairs.
    for ex in exercises:
        ex_id = ex["id"]
        _ensure_node(
            w,
            seen,
            ex_id,
            "Exercise",
            "movement_clinical",
            name=ex.get("name", ex_id),
            is_bilateral=ex.get("is_bilateral", False),
            side=ex.get("side"),
            priority_tier=ex.get("priority_tier"),
            muscle_groups=ex.get("muscle_groups", []),
        )

        # Equipment the exercise REQUIRES (empty ⇒ bodyweight). Eligibility =
        # required ⊆ member-owned (kg.equipment); no required edges = always do-able.
        for eq in ex.get("equipment_required", []) or []:
            eqid = equipment_id(eq)
            _ensure_node(w, seen, eqid, "Equipment", "movement_clinical", label=eq)
            _edge(w, ex_id, eqid, "REQUIRES")

        for pat in ex.get("movement_patterns", []):
            pid = pattern_id(pat)
            _ensure_node(w, seen, pid, "MovementPattern", "movement_clinical", label=pat)
            _edge(w, ex_id, pid, "USES_PATTERN")

        affected_regions: set[str] = set()
        for j in ex.get("joints_loaded", []):
            jid = joint_id(j)
            _edge(w, ex_id, jid, "STRESSES")
            region = _JOINT_REGION.get(j)
            if region is not None:
                affected_regions.add(region_id(region))
        for rid in affected_regions:
            _edge(w, ex_id, rid, "AFFECTS_REGION")

    # Third pass: BILATERAL_PAIR edges, made symmetric (the closure must traverse
    # to the un-injured side). Emit ONLY when the partner exists in this catalog —
    # the sample dataset references some pair ids whose partner rows aren't present,
    # and a dangling edge would create a model-less node that breaks traversal.
    by_id = {ex["id"] for ex in exercises}
    for ex in exercises:
        pair = ex.get("bilateral_pair_id")
        if not pair or pair not in by_id:
            continue
        ex_id = ex["id"]
        _edge(w, ex_id, pair, "BILATERAL_PAIR")
        _edge(w, pair, ex_id, "BILATERAL_PAIR")  # symmetric


def ingest_member_context(w: WriteGraph, member: dict, seen: set[str]) -> str:
    """Materialise the member_context subgraph + clinical Conditions for injuries.

    Returns the member node id. Each injury becomes a Condition node (movement_
    clinical) linked from the Member (member_context) via HAS_CONDITION, with
    SENSITIZES -> the injured Joint and CONTRAINDICATES -> the clinically-derived
    MovementPatterns for that joint.
    """
    profile = member.get("profile", {})
    member_id = profile["id"]
    # Left-rail snapshot fields are denormalized onto the Member node so GET
    # /members hydrates from one walked node (goals/preferences are NOT separate
    # Goal/Preference nodes — B-KG2-07 stays deferred; this is display data).
    _ensure_node(
        w,
        seen,
        member_id,
        "Member",
        "member_context",
        name=profile.get("name"),
        tier=profile.get("tier"),
        age=profile.get("age"),
        member_since=profile.get("member_since"),
        goals=[g["text"] for g in member.get("goals", []) if g.get("text")],
        goals_detailed=[
            {"text": g["text"], "priority": g.get("priority"), "targetDate": g.get("target_date")}
            for g in member.get("goals", [])
            if g.get("text")
        ],
        session_pref=member.get("preferences", {}).get("preferred_session_minutes"),
    )

    # Caseload edge (anti-IDOR, A2-R25): the member's coach SERVES this member.
    # `Practitioner -FOR_MEMBER-> Member` is the authorization seam the copilot
    # traverses — a coach may only pull context for members on its caseload.
    coach_id = profile.get("coach_id")
    if coach_id:
        pid = practitioner_id(coach_id)
        _ensure_node(
            w, seen, pid, "Practitioner", "member_context", coach_id=coach_id
        )
        _edge(w, pid, member_id, "FOR_MEMBER")

    # Equipment the member OWNS (their `available` set). Forward-compat: travel/hotel
    # environmental objects (chair/towel/wall…) join this SAME set later via AFFORDS —
    # eligibility (required ⊆ available) is unchanged. See DECISIONS.md.
    for eq in member.get("equipment_available", []) or []:
        eqid = equipment_id(eq)
        _ensure_node(w, seen, eqid, "Equipment", "movement_clinical", label=eq)
        _edge(w, member_id, eqid, "OWNS_EQUIPMENT")

    for injury in member.get("injuries", []):
        cid = condition_id(injury["id"])
        _ensure_node(
            w,
            seen,
            cid,
            "Condition",
            "movement_clinical",
            region=injury.get("region"),
            joint=injury.get("joint"),
            status=injury.get("status"),
            severity=injury.get("severity"),
            notes=injury.get("notes"),
        )
        _edge(w, member_id, cid, "HAS_CONDITION")

        injured_joint = injury.get("joint")
        if injured_joint:
            jid = joint_id(injured_joint)
            # The joint node already exists if any exercise loads it; ensure anyway.
            _ensure_node(
                w, seen, jid, "Joint", "movement_clinical", label=injured_joint
            )
            region = _JOINT_REGION.get(injured_joint)
            if region is not None:
                rid = region_id(region)
                _ensure_node(
                    w, seen, rid, "BodyRegion", "movement_clinical", label=region
                )
                part_of_key = f"_partof::{jid}->{rid}"
                if part_of_key not in seen:
                    _edge(w, jid, rid, "PART_OF")
                    seen.add(part_of_key)
            _edge(w, cid, jid, "SENSITIZES")

            for pat in sorted(_JOINT_CONTRAINDICATED_PATTERNS.get(injured_joint, set())):
                pid = pattern_id(pat)
                # Ensure the pattern node exists even if no catalog exercise uses it.
                _ensure_node(
                    w, seen, pid, "MovementPattern", "movement_clinical", label=pat
                )
                _edge(w, cid, pid, "CONTRAINDICATES")

    # ── feature_6 / A2-R19 · longitudinal coach-copilot subgraph ──────────────
    # Deterministic: slugged member-scoped ids, copied/derived numeric props, no
    # LLM/network. The copilot walks ONLY these nodes — the `adherence.trend` and
    # `coach_brief.morning_tasks` prose are NOT ingested (the brief is rebuilt from
    # the graph so every fact is walkable, never copied prose).

    # AdherencePoint — one per weekly completion entry.
    for entry in member.get("adherence", {}).get("weekly_completion_pct", []):
        aid = adherence_point_id(member_id, entry["week_of"])
        _ensure_node(
            w, seen, aid, "AdherencePoint", "member_context",
            week_of=entry["week_of"], pct=entry["pct"],
        )
        _edge(w, member_id, aid, "HAS_ADHERENCE_POINT")

    # SleepSummary — exactly one, carrying the 7-day series + derived stats. Only
    # ingested when the series is non-empty (absence is the thinContext trigger).
    series = member.get("biomarkers", {}).get("sleep_hours_last_7_days", [])
    if series:
        sid = sleep_summary_id(member_id)
        _ensure_node(
            w, seen, sid, "SleepSummary", "member_context",
            hours_last_7=list(series),
            avg_hours=round(sum(series) / len(series), 2),
            nights_below_7=sum(1 for h in series if h < 7),
        )
        _edge(w, member_id, sid, "HAS_SLEEP_SUMMARY")

    # WorkoutSession — one per workout_history entry.
    for entry in member.get("workout_history", []):
        wid = workout_session_id(member_id, entry["date"])
        _ensure_node(
            w, seen, wid, "WorkoutSession", "member_context",
            date=entry["date"], title=entry.get("title"),
            completed=entry.get("completed", False),
            duration_min=entry.get("duration_min"), rpe=entry.get("rpe"),
        )
        _edge(w, member_id, wid, "COMPLETED")

    # ChurnSignal — exactly one, when coach_brief.churn_risk is present.
    churn = member.get("coach_brief", {}).get("churn_risk")
    if churn:
        cid = churn_signal_id(member_id)
        _ensure_node(
            w, seen, cid, "ChurnSignal", "member_context",
            level=_CHURN_LEVEL[churn["level"]], reasons=list(churn.get("reasons", [])),
        )
        _edge(w, member_id, cid, "HAS_CHURN_SIGNAL")

    # Medication — pharmacotherapy context (e.g. GLP-1 RA). The graph records the
    # FULL list as walkable nodes; the copilot surfaces only ACTIVE ones (the
    # state-based coaching rule). Coach-framed props ONLY — no dose/titration
    # directives (CDS/SaMD boundary, DECISIONS.md #8).
    for med in member.get("medications", []):
        mid = medication_id(member_id, med["id"])
        _ensure_node(
            w, seen, mid, "Medication", "member_context",
            name=med.get("name"),
            class_id=med.get("class_id"),
            indication=med.get("indication"),
            route=med.get("route"),
            start_date=med.get("start_date"),
            status=med.get("status"),
            expected_weight_loss_rate_kg_per_week=med.get(
                "expected_weight_loss_rate_kg_per_week"
            ),
            side_effect_flags=list(med.get("side_effect_flags", [])),
            monitoring_focus=list(med.get("monitoring_focus", [])),
        )
        _edge(w, member_id, mid, "TAKES_MEDICATION")

    # ── A2-R20 · Labs / biomarkers (DESCRIPTIVE, coach-framed — NOT clinical) ──
    # Each present marker becomes a walkable node so the copilot describes values
    # from the graph, never from fabricated numerals. Absent values are OMITTED
    # (no node, no fabrication). Props are descriptive only (name/value/unit/date
    # + a typical-range band where one is defined) — no diagnosis, no verdict.
    biomarkers = member.get("biomarkers", {})

    # Biomarker: resting HR + HRV (single point each), and the weight-trend series
    # (one node per dated sample, so QoQ/trend is a real walked series).
    for key, name, unit in (("resting_hr", "Resting HR", "bpm"), ("hrv", "HRV", "ms")):
        value = biomarkers.get(f"{key}_bpm" if key == "resting_hr" else f"{key}_ms")
        if value is None:
            continue
        bid = biomarker_id(member_id, key)
        _ensure_node(
            w, seen, bid, "Biomarker", "member_context",
            name=name, value=value, unit=unit,
        )
        _edge(w, member_id, bid, "HAS_BIOMARKER")

    for sample in biomarkers.get("weight_trend_kg", []):
        if sample.get("kg") is None:
            continue
        bid = biomarker_id(member_id, f"weight_{sample['date']}")
        _ensure_node(
            w, seen, bid, "Biomarker", "member_context",
            name="Weight", value=sample["kg"], unit="kg",
            date=sample.get("date"), series="weight_trend",
        )
        _edge(w, member_id, bid, "HAS_BIOMARKER")

    # LabResult: each blood-panel marker + each DEXA value present.
    labs = member.get("labs", {})
    blood = labs.get("blood_panel") or {}
    blood_date = blood.get("date")
    for jkey, name, unit, band in _BLOOD_PANEL_MARKERS:
        value = blood.get(jkey)
        if value is None:
            continue
        lid = lab_result_id(member_id, jkey)
        props: dict = {"name": name, "value": value, "unit": unit, "date": blood_date}
        if band is not None:
            props["ref_low"], props["ref_high"] = band
        _ensure_node(w, seen, lid, "LabResult", "member_context", **props)
        _edge(w, member_id, lid, "HAS_LAB_RESULT")

    dexa = labs.get("dexa_scan") or {}
    dexa_date = dexa.get("date")
    for jkey, name, unit, band in _DEXA_MARKERS:
        value = dexa.get(jkey)
        if value is None:
            continue
        lid = lab_result_id(member_id, jkey)
        props = {"name": name, "value": value, "unit": unit, "date": dexa_date}
        if band is not None:
            props["ref_low"], props["ref_high"] = band
        _ensure_node(w, seen, lid, "LabResult", "member_context", **props)
        _edge(w, member_id, lid, "HAS_LAB_RESULT")

    return member_id


def ingest_ontology(w: WriteGraph, exercises: list[dict], seen: set[str]) -> None:
    """Materialise the A2-R16 ontology-alignment layer (deterministic, no LLM).

    For each entry in ONTOLOGY_MAPPINGS:
      * upsert a CatalogTerm node (the catalog/free-text term),
      * upsert the canonical OntologyConcept node carrying its external id
        (`ontology` + `externalId`; SNOMED CT codes also surfaced as `snomedct`),
      * link them with the predicate's SKOS edge (exact->SKOS_EXACT_MATCH,
        close->SKOS_CLOSE_MATCH),
      * and, for movement_pattern / equipment terms, emit Exercise -ALIGNED_TO->
        OntologyConcept for every catalog Exercise that uses that pattern /
        requires that equipment (the exercise itself grounds onto the ontology).
    """
    for m in ONTOLOGY_MAPPINGS:
        term, kind = m["term"], m["kind"]
        ontology, external_id = m["ontology"], m["externalId"]

        tid = catalog_term_id(term)
        _ensure_node(
            w, seen, tid, "CatalogTerm", "movement_clinical", label=term, kind=kind
        )

        cid = ontology_concept_id(ontology, external_id)
        concept_props: dict = {
            "label": m.get("conceptLabel", term),
            "ontology": ontology,
            "externalId": external_id,
        }
        # SNOMED CT codes are also surfaced under `snomedct` for direct lookup.
        if ontology == "SNOMEDCT":
            concept_props["snomedct"] = external_id
        _ensure_node(
            w, seen, cid, "OntologyConcept", "movement_clinical", **concept_props
        )

        skos_edge = _PREDICATE_EDGE[m["predicate"]]
        skos_key = f"_skos::{tid}-{skos_edge}->{cid}"
        if skos_key not in seen:
            _edge(w, tid, cid, skos_edge)
            seen.add(skos_key)

        # Derive Exercise -ALIGNED_TO-> OntologyConcept deterministically.
        if kind == "movement_pattern":
            for ex in exercises:
                if term in ex.get("movement_patterns", []):
                    _aligned_to(w, seen, ex["id"], cid)
        elif kind == "equipment":
            term_lower = term.lower()
            for ex in exercises:
                if any(
                    term_lower == e.lower()
                    for e in ex.get("equipment_required", [])
                ):
                    _aligned_to(w, seen, ex["id"], cid)


def _aligned_to(w: WriteGraph, seen: set[str], ex_id: str, concept_id: str) -> None:
    """Emit Exercise -ALIGNED_TO-> OntologyConcept once (idempotent)."""
    key = f"_aligned::{ex_id}->{concept_id}"
    if key in seen:
        return
    _edge(w, ex_id, concept_id, "ALIGNED_TO")
    seen.add(key)


def populate_graph(
    w: WriteGraph,
    exercises_path: Path | str = EXERCISES_PATH,
    members_dir: Path | str = MEMBERS_DIR,
) -> None:
    """Ingest the seed datasets into ANY WriteGraph (in-memory OR Neo4j).

    The shared movement_clinical catalog + ontology load ONCE; EVERY member file
    in `members_dir` (sorted for determinism) is ingested as its own
    member_context subgraph via `ingest_member_context`. Each member is also
    placed on the demo session coach's caseload (Practitioner(SESSION_COACH_ID)
    -FOR_MEMBER-> Member) so the dashboard's member switcher works; the member's
    OWN coach edge still exists for display, and a member not wired here 403s.

    Construction is deterministic, so re-running over the same store is a no-op
    (every node/edge MERGEs by id) — the Neo4j boot path relies on this.
    """
    exercises = json.loads(Path(exercises_path).read_text())
    member_paths = sorted(Path(members_dir).glob("*.json"))
    seen: set[str] = set()

    ingest_exercises(w, exercises, seen)

    session_pid = practitioner_id(SESSION_COACH_ID)
    _ensure_node(
        w, seen, session_pid, "Practitioner", "member_context",
        coach_id=SESSION_COACH_ID,
    )
    for path in member_paths:
        member = json.loads(path.read_text())
        member_id = ingest_member_context(w, member, seen)
        _edge(w, session_pid, member_id, "FOR_MEMBER")

    ingest_ontology(w, exercises, seen)


def load_graph(
    exercises_path: Path | str = EXERCISES_PATH,
    members_dir: Path | str = MEMBERS_DIR,
) -> InMemoryGraph:
    """Build and return an in-memory graph populated from the seed datasets.

    Hands the retrieval/safety path ONLY `.read()`; ingestion uses `.write()`.
    """
    store = InMemoryGraph()
    populate_graph(store.write(), exercises_path, members_dir)
    return store
