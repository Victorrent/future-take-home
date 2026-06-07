"""Ontology / SKOS grounding — A2-R16.

Asserts `load_graph()` materialises the ontology-alignment layer of the
movement_clinical subgraph: a deterministic set of CatalogTerm nodes, each
SKOS-mapped (skos:exactMatch / skos:closeMatch) to a canonical OntologyConcept
that carries its external id (SNOMED CT code / OPE / COPPER class), plus at
least one Exercise -ALIGNED_TO-> OntologyConcept edge.

Hermetic: no LLM, no network, no Neo4j — just the in-memory graph built from the
seed datasets. Mirrors the FROZEN TYPED SEAM (SkosMapping / Ontology in
../../schemas/a2-wireframe.ts):

    CatalogTerm -SKOS_EXACT_MATCH|SKOS_CLOSE_MATCH-> OntologyConcept
    Exercise    -ALIGNED_TO->                        OntologyConcept

Required groundings (per the task spec):
  * a knee/joint term  -> a SNOMED CT concept (props carry the snomedct code)
  * 'kettlebell' equip -> an OPE concept
  * a squat MovementPattern -> an OPE/COPPER concept
  * >=1 Exercise -ALIGNED_TO-> OntologyConcept
"""

from __future__ import annotations

from kg.graph_store import ReadGraph
from kg.ingest import load_graph

# SKOS mapping edges (CatalogTerm -> OntologyConcept).
_SKOS_EDGES = ("SKOS_EXACT_MATCH", "SKOS_CLOSE_MATCH")


def _read() -> ReadGraph:
    return load_graph().read()


def _ontology_of(read: ReadGraph, concept_id: str) -> str | None:
    node = read.get_node(concept_id)
    return None if node is None else node.props.get("ontology")


def _skos_targets(read: ReadGraph, term_id: str) -> list[str]:
    """OntologyConcept ids a CatalogTerm SKOS-maps to (either predicate)."""
    out: list[str] = []
    for etype in _SKOS_EDGES:
        out.extend(read.neighbors(term_id, etype))
    return out


def _catalog_skos_pairs(read: ReadGraph) -> list[tuple[object, str, str]]:
    """All (CatalogTerm node, edge_type, OntologyConcept id) SKOS mappings."""
    pairs: list[tuple[object, str, str]] = []
    for term in read.nodes_by_type("CatalogTerm"):
        for etype in _SKOS_EDGES:
            for concept_id in read.neighbors(term.id, etype):
                pairs.append((term, etype, concept_id))
    return pairs


# ── 1 · >=5 CatalogTerm -SKOS-> OntologyConcept mappings materialise ──────────
def test_at_least_five_skos_mappings_to_ontology_concepts():
    read = _read()
    pairs = _catalog_skos_pairs(read)
    assert len(pairs) >= 5, (
        f"expected >=5 CatalogTerm-(SKOS)->OntologyConcept mappings, got {len(pairs)}"
    )
    # Every SKOS target must be a real OntologyConcept node (no dangling edges).
    concept_ids = {c.id for c in read.nodes_by_type("OntologyConcept")}
    for term, etype, concept_id in pairs:
        assert concept_id in concept_ids, (
            f"{term.id} -{etype}-> {concept_id}: target is not an OntologyConcept"
        )


# ── 2 · a knee/joint term -> SNOMED CT concept carrying the snomedct code ─────
def test_knee_term_maps_to_snomedct_concept_with_code():
    read = _read()
    terms = read.nodes_by_type("CatalogTerm")
    knee_terms = [
        t for t in terms if "knee" in str(t.props.get("label", t.id)).lower()
    ]
    assert knee_terms, "expected a knee/joint CatalogTerm in the ontology layer"

    grounded_snomed = False
    for term in knee_terms:
        for concept_id in _skos_targets(read, term.id):
            concept = read.get_node(concept_id)
            assert concept is not None
            if concept.props.get("ontology") == "SNOMEDCT":
                # The external SNOMED CT code must travel in the concept props.
                code = concept.props.get("snomedct") or concept.props.get("externalId")
                assert code, f"{concept_id}: SNOMED CT concept missing its code in props"
                grounded_snomed = True
    assert grounded_snomed, (
        "a knee/joint CatalogTerm must SKOS-map to a SNOMED CT OntologyConcept"
    )


# ── 3 · 'kettlebell' equipment term -> an OPE concept ─────────────────────────
def test_kettlebell_term_maps_to_ope_concept():
    read = _read()
    terms = read.nodes_by_type("CatalogTerm")
    kb_terms = [
        t for t in terms if "kettlebell" in str(t.props.get("label", t.id)).lower()
    ]
    assert kb_terms, "expected a 'kettlebell' equipment CatalogTerm"

    ontologies = {
        _ontology_of(read, cid)
        for t in kb_terms
        for cid in _skos_targets(read, t.id)
    }
    assert "OPE" in ontologies, (
        f"'kettlebell' must SKOS-map to an OPE OntologyConcept; got {ontologies}"
    )


# ── 4 · a squat MovementPattern term -> an OPE/COPPER concept ─────────────────
def test_squat_pattern_maps_to_ope_or_copper_concept():
    read = _read()
    terms = read.nodes_by_type("CatalogTerm")
    squat_terms = [
        t for t in terms if "squat" in str(t.props.get("label", t.id)).lower()
    ]
    assert squat_terms, "expected a squat MovementPattern CatalogTerm"

    ontologies = {
        _ontology_of(read, cid)
        for t in squat_terms
        for cid in _skos_targets(read, t.id)
    }
    assert ontologies & {"OPE", "COPPER"}, (
        f"a squat MovementPattern must SKOS-map to an OPE/COPPER concept; got {ontologies}"
    )


# ── 5 · >=1 Exercise -ALIGNED_TO-> OntologyConcept ────────────────────────────
def test_at_least_one_exercise_aligned_to_ontology_concept():
    read = _read()
    concept_ids = {c.id for c in read.nodes_by_type("OntologyConcept")}
    assert concept_ids, "expected OntologyConcept nodes to exist"

    aligned: list[tuple[str, str]] = []
    for ex in read.nodes_by_type("Exercise"):
        for concept_id in read.neighbors(ex.id, "ALIGNED_TO"):
            aligned.append((ex.id, concept_id))

    assert aligned, "expected >=1 Exercise -ALIGNED_TO-> OntologyConcept edge"
    # Every ALIGNED_TO target must be a real OntologyConcept (no dangling edges).
    for ex_id, concept_id in aligned:
        assert concept_id in concept_ids, (
            f"{ex_id} -ALIGNED_TO-> {concept_id}: target is not an OntologyConcept"
        )
