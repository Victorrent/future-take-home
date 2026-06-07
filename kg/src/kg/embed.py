"""Embedder seam — a deterministic, lightweight vectorizer (v1-core).

The resolver's 3rd pass and retrieval's vector rank share ONE Embedder instance
(BUILD_PLAN: "the embedder loads anyway for retrieval's vector ... reuse one
model"). v1-core ships a TF-IDF embedder (scikit-learn) — fully offline,
deterministic, no model download, no network. A real sentence-transformer is a
swappable `Embedder` implementation; it is NOT installed in this build.

`Embedder` is the interface every consumer binds to:
    fit(corpus)  -> warm the vocabulary (idempotent; deterministic)
    encode(texts)-> dense float matrix (numpy), L2-normalized rows
    similarity(a, b) -> cosine in [0, 1] for two raw strings

Cosine over L2-normalized rows is the dot product, so retrieval and the resolver
share one similarity definition.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer


@runtime_checkable
class Embedder(Protocol):
    """The vectorizer seam shared by resolve.py and retrieve.py."""

    def fit(self, corpus: list[str]) -> None:
        """Warm the vocabulary over a corpus (deterministic, idempotent)."""
        ...

    def encode(self, texts: list[str]) -> np.ndarray:
        """Encode texts to an (n, d) float matrix with L2-normalized rows."""
        ...

    def similarity(self, a: str, b: str) -> float:
        """Cosine similarity in [0, 1] between two raw strings."""
        ...


def _l2_normalize(matrix: np.ndarray) -> np.ndarray:
    """Row-wise L2 normalization; zero rows stay zero (no divide-by-zero)."""
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0.0] = 1.0
    return matrix / norms


class TfidfEmbedder:
    """Deterministic TF-IDF embedder (the v1-core default Embedder).

    Character n-grams (analyzer='char_wb') make it robust to the short,
    typo-prone free-text terms the resolver sees ("kettlebell", "knee") while
    staying purely lexical and offline. A transformer impl would swap in here.
    """

    def __init__(self) -> None:
        # char_wb n-grams: resilient to morphology/typos in short terms;
        # deterministic given the same corpus.
        self._vectorizer = TfidfVectorizer(
            analyzer="char_wb", ngram_range=(2, 4), lowercase=True
        )
        self._fitted = False

    def fit(self, corpus: list[str]) -> None:
        # Deterministic: sort + dedupe so fit() is stable regardless of caller
        # ordering. Empty corpus is a no-op (encode then yields zero vectors).
        cleaned = sorted({c for c in corpus if c and c.strip()})
        if not cleaned:
            self._fitted = False
            return
        self._vectorizer.fit(cleaned)
        self._fitted = True

    def encode(self, texts: list[str]) -> np.ndarray:
        if not self._fitted or not texts:
            # No vocabulary (or nothing to encode) → zero matrix; callers treat
            # an all-zero row as "no signal" (similarity 0).
            width = 1
            return np.zeros((len(texts), width), dtype=float)
        matrix = self._vectorizer.transform(texts).toarray().astype(float)
        return _l2_normalize(matrix)

    def similarity(self, a: str, b: str) -> float:
        encoded = self.encode([a, b])
        # Rows are L2-normalized, so cosine == dot product. Clamp to [0, 1].
        score = float(np.dot(encoded[0], encoded[1]))
        if score < 0.0:
            return 0.0
        if score > 1.0:
            return 1.0
        return score
