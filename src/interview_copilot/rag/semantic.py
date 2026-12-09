"""In-memory cosine search over embeddings of the local knowledge base."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from time import perf_counter

import numpy as np
from numpy.typing import NDArray

from .embeddings import EmbeddingError, EmbeddingProvider, QueryEmbeddingDimensionError
from .ingestion import Chunk
from .retrieval import DEFAULT_TOP_K, SearchHit, SearchResults


@dataclass(frozen=True, slots=True)
class SemanticSearchResults(SearchResults):
    query_embedding_ms: float
    similarity_ms: float
    query_ms: float


class SemanticRetriever:
    """Embed each chunk once and reuse the normalized vectors across profile searches."""

    def __init__(
        self,
        chunks: Iterable[Chunk],
        provider: EmbeddingProvider,
        *,
        document_embeddings: Sequence[Sequence[float]] | None = None,
    ) -> None:
        self._provider = provider
        self._chunks = tuple(chunk for chunk in chunks if chunk.embedding_text())
        self._members: dict[str, list[int]] = defaultdict(list)
        for index, chunk in enumerate(self._chunks):
            for profile in set(chunk.profiles):
                self._members[profile].append(index)

        if not self._chunks:
            self._vectors = np.empty((0, 0), dtype=np.float64)
            return

        if document_embeddings is None:
            document_embeddings = provider.embed_documents([chunk.embedding_text() for chunk in self._chunks])
        vectors = _embedding_array(document_embeddings, "Document embeddings")
        if vectors.ndim != 2 or vectors.shape[0] != len(self._chunks):
            raise EmbeddingError(f"Expected {len(self._chunks)} document embedding vectors")
        self._vectors = _normalize_rows(vectors, "Document embeddings")

    def search(
        self,
        query: str,
        *,
        profile: str | None = None,
        top_k: int = DEFAULT_TOP_K,
    ) -> SemanticSearchResults:
        started = perf_counter()
        if type(top_k) is not int or top_k <= 0:
            raise ValueError("top_k must be a positive integer")

        members = None if profile is None else self._members.get(profile, [])
        searched_chunks = len(self._chunks) if members is None else len(members)
        query = query.strip()
        if not searched_chunks or not query:
            return SemanticSearchResults((), searched_chunks, 0.0, 0.0, (perf_counter() - started) * 1000)

        embedding_started = perf_counter()
        query_embedding = self._provider.embed_query(query)
        query_embedding_ms = (perf_counter() - embedding_started) * 1000

        dimensions = self._vectors.shape[1]
        query_vector = _embedding_array(query_embedding, "Query embedding")
        if query_vector.ndim != 1:
            raise EmbeddingError("Query embedding must be a one-dimensional vector")
        query_unit = _normalize_rows(query_vector[np.newaxis, :], "Query embedding")[0]
        if len(query_unit) != dimensions:
            raise QueryEmbeddingDimensionError(dimensions, len(query_unit))

        similarity_started = perf_counter()
        eligible_vectors = self._vectors if members is None else self._vectors[members, :]
        scores = eligible_vectors @ query_unit
        np.clip(scores, -1.0, 1.0, out=scores)
        similarity_ms = (perf_counter() - similarity_started) * 1000

        indices = range(searched_chunks) if members is None else members
        hits = (SearchHit(self._chunks[index], float(score)) for index, score in zip(indices, scores, strict=True))
        ranked = sorted(hits, key=lambda hit: (-hit.score, hit.chunk.path, hit.chunk.id))
        return SemanticSearchResults(
            tuple(ranked[:top_k]),
            searched_chunks,
            query_embedding_ms,
            similarity_ms,
            (perf_counter() - started) * 1000,
        )


def _embedding_array(
    vectors: Sequence[float] | Sequence[Sequence[float]], label: str
) -> NDArray[np.float64]:
    try:
        values = np.asarray(vectors)
        if values.dtype.kind not in "iuf":
            raise EmbeddingError(f"{label} must contain real numbers")
        with np.errstate(over="ignore", invalid="ignore"):
            values = values.astype(np.float64, copy=False)
    except (TypeError, ValueError, OverflowError) as error:
        raise EmbeddingError(f"{label} must contain vectors of equal dimensions and real numbers") from error
    if not np.isfinite(values).all():
        raise EmbeddingError(f"{label} must contain only finite numbers")
    return values


def _normalize_rows(values: NDArray[np.float64], label: str) -> NDArray[np.float64]:
    if values.shape[1] == 0:
        raise EmbeddingError(f"{label} must contain nonempty vectors")
    scale = np.max(np.abs(values), axis=1, keepdims=True)
    if np.any(scale == 0):
        raise EmbeddingError(f"{label} must contain nonzero vectors")
    # Scaling by the largest magnitude first keeps the norm finite for very large or small inputs.
    scaled = values / scale
    return scaled / np.linalg.norm(scaled, axis=1, keepdims=True)
