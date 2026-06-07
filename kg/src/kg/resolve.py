"""3-pass concept resolver with ABSTAIN — exact -> fuzzy -> embedding.

A2-R17: map a free-text term from the ask ("bad knee", "kettlebell") onto a
canonical graph node id. Three passes, tried in order; the FIRST pass that
clears its threshold wins:

    1. exact     — normalized string match against node label/name/id.
    2. fuzzy     — difflib ratio against candidate labels (stdlib, no install).
    3. embedding — cosine over the SHARED Embedder (TF-IDF; transformer later).

ABSTAIN is the whole point: a term that no pass resolves above threshold is
NEVER silently guessed. It returns a ConceptResolution with
status='unresolved', or status='ambiguous' when the top candidates are too
close to separate. Safety must come from traversal, so a wrong guess here is
worse than an honest abstain — the runtime degrades on unresolved/ambiguous.

PoLP: the resolver is handed ONLY a ReadGraph. It never holds a writer.
"""

from __future__ import annotations

from difflib import SequenceMatcher

from kg.embed import Embedder, TfidfEmbedder
from kg.graph_store import ReadGraph
from kg.models import (
    ConceptResolution,
    NodeType,
    ResolutionCandidate,
    ResolverPass,
)

# Per-pass accept thresholds (confidence must be >= threshold to resolve).
EXACT_THRESHOLD = 1.0
FUZZY_THRESHOLD = 0.82
EMBED_THRESHOLD = 0.55

# Below this top score, even the best candidate is too weak -> unresolved.
# Between this and the pass threshold, a near-tie of the top two -> ambiguous.
AMBIGUITY_MARGIN = 0.08

# Node types a free-text concept can resolve to (the safety-relevant clinical
# entities + equipment/preference targets). Defaults cover the v1-core ask.
DEFAULT_RESOLVABLE_TYPES: tuple[NodeType, ...] = (
    "Condition",
    "Joint",
    "BodyRegion",
    "MovementPattern",
    "Equipment",
)


def _normalize(text: str) -> str:
    """Lowercase, collapse whitespace — the canonical comparison form."""
    return " ".join(text.lower().split())


def _label_of(props: dict, fallback: str) -> str:
    """Best human label for a node (label > name > id)."""
    return str(props.get("label") or props.get("name") or fallback)


def _fuzzy(a: str, b: str) -> float:
    """difflib similarity ratio in [0, 1] (stdlib — no install)."""
    return SequenceMatcher(None, a, b).ratio()


class ConceptResolver:
    """3-pass resolver over a ReadGraph, sharing one Embedder with retrieval."""

    def __init__(
        self,
        read_graph: ReadGraph,
        embedder: Embedder | None = None,
        resolvable_types: tuple[NodeType, ...] = DEFAULT_RESOLVABLE_TYPES,
    ) -> None:
        self._g = read_graph
        self._embedder = embedder or TfidfEmbedder()
        self._types = resolvable_types

        # Build the candidate index once: (node_id, normalized_label, raw_label).
        self._candidates: list[tuple[str, str, str]] = []
        for ntype in self._types:
            for node in self._g.nodes_by_type(ntype):
                label = _label_of(node.props, node.id)
                self._candidates.append((node.id, _normalize(label), label))

        # Warm the SHARED embedder on the candidate labels so the 3rd pass and
        # retrieval's vector share one fitted vocabulary.
        self._embedder.fit([raw for _, _, raw in self._candidates])

    # ── public API ────────────────────────────────────────────────────────────
    def resolve(self, raw_term: str) -> ConceptResolution:
        """Resolve one raw term through the 3 passes, abstaining if unsure."""
        term_norm = _normalize(raw_term)

        # Pass 1 — exact.
        exact = [
            ResolutionCandidate(nodeId=nid, score=1.0)
            for nid, norm, _ in self._candidates
            if norm == term_norm
        ]
        if len(exact) == 1:
            return self._resolved(raw_term, exact[0], "exact", EXACT_THRESHOLD, exact)
        if len(exact) > 1:
            # Multiple exact label matches -> genuinely ambiguous, don't guess.
            return self._abstain(raw_term, "exact", EXACT_THRESHOLD, exact, "ambiguous")

        # Pass 2 — fuzzy (difflib).
        fuzzy = sorted(
            (
                ResolutionCandidate(nodeId=nid, score=round(_fuzzy(term_norm, norm), 4))
                for nid, norm, _ in self._candidates
            ),
            key=lambda c: c.score,
            reverse=True,
        )
        decision = self._decide(raw_term, fuzzy, "fuzzy", FUZZY_THRESHOLD)
        if decision is not None:
            return decision

        # Pass 3 — embedding (shared Embedder).
        embed = sorted(
            (
                ResolutionCandidate(
                    nodeId=nid, score=round(self._embedder.similarity(raw_term, raw), 4)
                )
                for nid, _, raw in self._candidates
            ),
            key=lambda c: c.score,
            reverse=True,
        )
        decision = self._decide(raw_term, embed, "embedding", EMBED_THRESHOLD)
        if decision is not None:
            return decision

        # No pass cleared its bar -> abstain (unresolved), keep top candidates.
        return self._abstain(
            raw_term, "embedding", EMBED_THRESHOLD, embed[:3], "unresolved"
        )

    def resolve_terms(self, raw_terms: list[str]) -> list[ConceptResolution]:
        return [self.resolve(t) for t in raw_terms]

    # ── decision helpers ───────────────────────────────────────────────────────
    def _decide(
        self,
        raw_term: str,
        ranked: list[ResolutionCandidate],
        via: ResolverPass,
        threshold: float,
    ) -> ConceptResolution | None:
        """Resolve / abstain for one pass, or return None to fall through.

        - top below threshold -> None (let the next pass try).
        - top >= threshold but near-tied with #2 -> ambiguous (don't guess).
        - top >= threshold and clearly separated -> resolved.
        """
        if not ranked:
            return None
        top = ranked[0]
        if top.score < threshold:
            return None
        runner_up = ranked[1].score if len(ranked) > 1 else 0.0
        if top.score - runner_up < AMBIGUITY_MARGIN:
            return self._abstain(raw_term, via, threshold, ranked[:3], "ambiguous")
        return self._resolved(raw_term, top, via, threshold, ranked[:3])

    def _resolved(
        self,
        raw_term: str,
        winner: ResolutionCandidate,
        via: ResolverPass,
        threshold: float,
        candidates: list[ResolutionCandidate],
    ) -> ConceptResolution:
        return ConceptResolution(
            rawTerm=raw_term,
            resolvedNodeId=winner.nodeId,
            resolvedVia=via,
            confidence=winner.score,
            threshold=threshold,
            status="resolved",
            candidates=candidates or None,
        )

    def _abstain(
        self,
        raw_term: str,
        via: ResolverPass,
        threshold: float,
        candidates: list[ResolutionCandidate],
        status: str,
    ) -> ConceptResolution:
        # ABSTAIN: never assign resolvedNodeId. confidence carries the top score
        # so callers can see how close it was; resolvedVia is null (no pass
        # accepted it).
        top_score = candidates[0].score if candidates else 0.0
        return ConceptResolution(
            rawTerm=raw_term,
            resolvedNodeId=None,
            resolvedVia=None,
            confidence=top_score,
            threshold=threshold,
            status=status,  # type: ignore[arg-type]  (Literal: ambiguous|unresolved)
            candidates=candidates or None,
        )
