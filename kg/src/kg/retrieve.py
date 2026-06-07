"""GraphRAG retrieval — build a RetrievedContextSlice from a ReadGraph.

A2-R3: two retrieval modes must BOTH contribute. Given a member + resolved
concepts, retrieval:

  1. Computes the GLOBAL safety exclusion (kg.safety.contraindicated_closure
     unioned over EVERY one of the member's conditions). This is the crown
     jewel — retrieval REUSES it, never re-derives or bypasses it.
  2. Graph traversal — walks Member-HAS_CONDITION-> Condition and the resolved
     concepts to find exercises related by movement pattern / joint, yielding
     `via='graph'` candidates (retrieval.graphHops > 0).
  3. Vector rank — encodes the ask + resolved-concept labels and ranks the 50
     exercises by cosine over the SHARED Embedder, yielding `via='vector'`
     matches (retrieval.vectorMatches > 0).
  4. POST-safety-filter: every contraindicated exercise (closure ∪ bilateral ∪
     part-of) is removed from candidateExercises BEFORE returning. The closure
     is GLOBAL — role-scoping limits what is SHOWN, never what CONSTRAINS.

PoLP: retrieval is handed ONLY a ReadGraph. The slice's `practitionerId` /
`roleId` are bound by the CALLER from the session (anti-IDOR), never derived
here.
"""

from __future__ import annotations

from kg.embed import Embedder, TfidfEmbedder
from kg.equipment import is_equipment_eligible, owned_equipment, substitute
from kg.graph_store import ReadGraph
from kg.models import (
    ConceptResolution,
    GraphNode,
    GraphPath,
    RetrievalStats,
    RetrievedContextSlice,
    ScoredExercise,
)
from kg.safety import contraindicated_closure

# Default vector score floor — a candidate must clear this to count as a vector
# match. Kept low because TF-IDF char-grams give modest absolute scores.
VECTOR_MATCH_FLOOR = 0.05
# Cap on how many candidates we return (the catalog is 50; this keeps slices
# small and deterministic).
MAX_CANDIDATES = 20


def _name_of(node: GraphNode) -> str:
    return str(node.props.get("name") or node.props.get("label") or node.id)


def global_contraindicated(read_graph: ReadGraph, member_id: str) -> set[str]:
    """GLOBAL union of the closure over ALL of the member's conditions.

    Mirrors the test_safety_closure globality test: union the deterministic
    closure across every Condition the member HAS_CONDITION, regardless of which
    practitioner role authored it. Role-scoping limits what is SHOWN, never what
    CONSTRAINS safety.
    """
    excluded: set[str] = set()
    for cond_id in read_graph.neighbors(member_id, "HAS_CONDITION"):
        excluded |= contraindicated_closure(read_graph, cond_id)
    return excluded


class GraphRagRetriever:
    """Assembles a RetrievedContextSlice from a ReadGraph (read-only, PoLP)."""

    def __init__(self, read_graph: ReadGraph, embedder: Embedder | None = None) -> None:
        self._g = read_graph
        self._embedder = embedder or TfidfEmbedder()

        # Index the catalog once: id -> Exercise node, plus the corpus the
        # vector rank scores over (name + movement-pattern labels reached via
        # USES_PATTERN). The embedder is fit on this corpus.
        self._exercises: list[GraphNode] = self._g.nodes_by_type("Exercise")
        self._corpus: dict[str, str] = {
            ex.id: self._exercise_text(ex) for ex in self._exercises
        }
        self._embedder.fit(list(self._corpus.values()))

    def _exercise_text(self, ex: GraphNode) -> str:
        """Searchable text for an exercise: name + its movement patterns."""
        parts = [_name_of(ex)]
        for edge in self._g.out_edges(ex.id, "USES_PATTERN"):
            pat = self._g.get_node(edge.to)
            if pat is not None:
                parts.append(str(pat.props.get("label") or pat.id))
        return " ".join(parts)

    # ── retrieval entry point ──────────────────────────────────────────────────
    def retrieve(
        self,
        member_id: str,
        ask: str,
        resolved: list[ConceptResolution],
        practitioner_id: str,
        role_id: str,
        available_equipment: set[str] | None = None,
    ) -> RetrievedContextSlice:
        # 1 · GLOBAL safety exclusion (reuse the green closure).
        excluded = global_contraindicated(self._g, member_id)

        # 1b · Equipment availability — drop exercises the member can't do; substitute
        # below. Composes with safety (substitutes are never contraindicated).
        # `blocked` = injury-unsafe ∪ equipment-unavailable.
        # `available_equipment` (override) REPLACES the owned set when the coach
        # simulates limited gear for this session; else the member's owned set.
        # Safety is unchanged — `excluded` already gates eligibility + substitution.
        owned = (
            available_equipment
            if available_equipment is not None
            else owned_equipment(self._g, member_id)
        )
        unavailable = {
            ex.id for ex in self._exercises
            if not is_equipment_eligible(self._g, ex.id, owned)
        }
        blocked = excluded | unavailable

        # Member conditions (for the slice + provenance).
        condition_ids = self._g.neighbors(member_id, "HAS_CONDITION")
        conditions = [
            n for n in (self._g.get_node(cid) for cid in condition_ids) if n is not None
        ]

        # 2 · Graph traversal candidates (via='graph') + provenance paths.
        graph_hits, graph_paths, graph_hops = self._graph_candidates(
            member_id, resolved, blocked
        )

        # 3 · Vector rank candidates (via='vector').
        vector_hits, vector_matches = self._vector_candidates(ask, resolved, blocked)

        # 3b · Regression-ladder substitution: for ask-relevant exercises blocked ONLY
        # by equipment (not injury), add the best same-pattern, eligible, safe variant.
        sub_hits, sub_paths = self._substitutions(resolved, owned, excluded, unavailable)
        for ex_id, weight in sub_hits.items():
            graph_hits[ex_id] = graph_hits.get(ex_id, 0.0) + weight
        graph_paths.extend(sub_paths)

        # 4 · Merge: an exercise found by BOTH modes is via='both' with summed
        # score. Both modes are required to have contributed (gate A2-R3).
        merged = self._merge(graph_hits, vector_hits)
        candidates = sorted(merged, key=lambda s: s.score, reverse=True)[:MAX_CANDIDATES]

        # POST-filter grounding signals (for the Hybrid grounding policy): how many
        # candidates the graph actually surfaced (via graph/both — survived safety),
        # and the strongest vector cosine. graphHops alone is misleading — it counts
        # ATTEMPTED hops, including ones whose exercises were all contraindicated.
        graph_candidate_count = sum(1 for c in candidates if c.via in ("graph", "both"))
        top_vector_score = max(vector_hits.values(), default=0.0)

        return RetrievedContextSlice(
            memberId=member_id,
            practitionerId=practitioner_id,
            roleId=role_id,
            resolved=resolved,
            conditions=conditions,
            contraindicatedExerciseIds=sorted(excluded),
            candidateExercises=candidates,
            provenance=graph_paths,
            retrieval=RetrievalStats(
                graphHops=graph_hops,
                vectorMatches=vector_matches,
                graphCandidateCount=graph_candidate_count,
                topVectorScore=top_vector_score,
            ),
        )

    # ── graph mode ──────────────────────────────────────────────────────────────
    def _graph_candidates(
        self,
        member_id: str,
        resolved: list[ConceptResolution],
        excluded: set[str],
    ) -> tuple[dict[str, float], list[GraphPath], int]:
        """Exercises reachable from resolved concepts, POST-safety-filter.

        For each RESOLVED concept that is a MovementPattern or Joint, find the
        exercises that USES_PATTERN / STRESSES it. Score by hop proximity.
        Records a GraphPath per concept hop for provenance, and counts hops.
        """
        hits: dict[str, float] = {}
        paths: list[GraphPath] = []
        hops = 0

        for res in resolved:
            if res.status != "resolved" or res.resolvedNodeId is None:
                continue
            node = self._g.get_node(res.resolvedNodeId)
            if node is None:
                continue

            # Concept -> exercises that engage it (incoming USES_PATTERN /
            # STRESSES / AFFECTS_REGION). These are *candidate* engagers; the
            # safety closure already removed the unsafe ones.
            for edge_type in ("USES_PATTERN", "STRESSES", "AFFECTS_REGION"):
                in_edges = self._g.in_edges(res.resolvedNodeId, edge_type)
                for edge in in_edges:
                    hops += 1
                    ex_id = edge.from_
                    if ex_id in excluded:
                        continue
                    ex = self._g.get_node(ex_id)
                    if ex is None or ex.type != "Exercise":
                        continue
                    hits[ex_id] = hits.get(ex_id, 0.0) + 1.0
                    paths.append(
                        GraphPath(
                            nodes=[ex, node],
                            edges=[edge],
                            summary=(
                                f"{_name_of(ex)} -{edge_type}-> "
                                f"{node.props.get('label') or node.id} "
                                f"(resolved from '{res.rawTerm}')"
                            ),
                        )
                    )

        return hits, paths, hops

    # ── equipment substitution ──────────────────────────────────────────────────
    def _substitutions(
        self,
        resolved: list[ConceptResolution],
        owned: set[str],
        contraindicated: set[str],
        unavailable: set[str],
    ) -> tuple[dict[str, float], list[GraphPath]]:
        """Substitute exercises blocked ONLY by equipment (not injury), via the ladder.

        For each resolved concept, find the exercises that engage it but are
        equipment-unavailable and NOT contraindicated, and replace each with the best
        same-pattern, eligible, injury-safe alternative (`kg.equipment.substitute`).
        Scale-down exhausted → no substitute (the plan states the limit, never fabricates).
        """
        relevant: set[str] = set()
        for res in resolved:
            if res.status != "resolved" or res.resolvedNodeId is None:
                continue
            for edge_type in ("USES_PATTERN", "STRESSES", "AFFECTS_REGION"):
                for edge in self._g.in_edges(res.resolvedNodeId, edge_type):
                    if edge.from_ in unavailable and edge.from_ not in contraindicated:
                        relevant.add(edge.from_)

        hits: dict[str, float] = {}
        paths: list[GraphPath] = []
        for ex_id in sorted(relevant):
            sub = substitute(self._g, ex_id, owned, contraindicated)
            if sub is None:
                continue
            hits[sub.exerciseId] = hits.get(sub.exerciseId, 0.0) + 1.0
            paths.append(sub.path)
        return hits, paths

    # ── vector mode ──────────────────────────────────────────────────────────────
    def _vector_candidates(
        self,
        ask: str,
        resolved: list[ConceptResolution],
        excluded: set[str],
    ) -> tuple[dict[str, float], int]:
        """Rank the catalog by cosine of (ask + resolved labels) vs exercise text.

        POST-safety-filter: contraindicated ids are skipped. Returns the per-id
        score map and the count of exercises that cleared the match floor.
        """
        query_terms = [ask] + [
            r.rawTerm for r in resolved if r.status == "resolved"
        ]
        query = " ".join(t for t in query_terms if t)

        hits: dict[str, float] = {}
        for ex in self._exercises:
            if ex.id in excluded:
                continue
            score = self._embedder.similarity(query, self._corpus[ex.id])
            if score >= VECTOR_MATCH_FLOOR:
                hits[ex.id] = round(score, 4)
        return hits, len(hits)

    # ── merge ─────────────────────────────────────────────────────────────────
    def _merge(
        self, graph_hits: dict[str, float], vector_hits: dict[str, float]
    ) -> list[ScoredExercise]:
        out: list[ScoredExercise] = []
        for ex_id in set(graph_hits) | set(vector_hits):
            in_graph = ex_id in graph_hits
            in_vector = ex_id in vector_hits
            via = "both" if (in_graph and in_vector) else ("graph" if in_graph else "vector")
            ex = self._g.get_node(ex_id)
            name = _name_of(ex) if ex is not None else ex_id
            score = round(graph_hits.get(ex_id, 0.0) + vector_hits.get(ex_id, 0.0), 4)
            out.append(
                ScoredExercise(exerciseId=ex_id, name=name, score=score, via=via)
            )
        return out
