"""Fuse lexical and semantic search rankings using weighted RRF."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from time import perf_counter
from typing import Self

from .embeddings import EmbeddingProvider, EmbeddingUnavailableError
from .inspection import current_inspection
from .ingestion import Chunk
from .retrieval import DEFAULT_TOP_K, BM25Retriever, Retriever, SearchHit, SearchResults


@dataclass(frozen=True, slots=True)
class HybridOptions:
    rrf_k: int = 60
    bm25_weight: float = 1.0
    semantic_weight: float = 1.0
    candidates: int = 20
    fallback_bm25: bool = False

    def __post_init__(self) -> None:
        if type(self.rrf_k) is not int or self.rrf_k < 0:
            raise ValueError("rrf_k must be a nonnegative integer")
        if type(self.candidates) is not int or self.candidates < 1:
            raise ValueError("candidates must be a positive integer")
        if not (self.bm25_weight > 0 and self.semantic_weight > 0 and isfinite(self.bm25_weight + self.semantic_weight)):
            raise ValueError("BM25 and semantic weights must be positive with a finite sum")


@dataclass(frozen=True, slots=True)
class RankingEntry:
    rank: int
    score: float


@dataclass(frozen=True, slots=True)
class HybridHit(SearchHit):
    bm25: RankingEntry | None
    semantic: RankingEntry | None


@dataclass(frozen=True, slots=True)
class HybridSearchResults(SearchResults):
    hits: tuple[HybridHit, ...]
    bm25_ms: float | None
    semantic_ms: float | None
    rrf_ms: float | None
    query_ms: float
    fallback_reason: str | None = None


class HybridRetriever:
    """Reuse two indexed retrievers and fuse their profile-filtered candidates."""

    def __init__(
        self,
        bm25: Retriever,
        semantic: Retriever | EmbeddingUnavailableError,
        options: HybridOptions = HybridOptions(),
    ) -> None:
        self._bm25 = bm25
        self._semantic = semantic
        self._options = options
        if isinstance(semantic, EmbeddingUnavailableError) and not options.fallback_bm25:
            raise semantic

    @classmethod
    def from_chunks(
        cls, chunks: Iterable[Chunk], provider: EmbeddingProvider, options: HybridOptions = HybridOptions(),
    ) -> Self:
        """Build both indices from the same chunks, retaining the documents across queries."""
        from .semantic import SemanticRetriever

        corpus = tuple(chunks)
        bm25 = BM25Retriever(corpus)
        semantic: Retriever | EmbeddingUnavailableError
        try:
            semantic = SemanticRetriever(corpus, provider)
        except EmbeddingUnavailableError as error:
            if not options.fallback_bm25:
                raise
            semantic = error
        return cls(bm25, semantic, options)

    def search(self, query: str, *, profile: str | None = None, top_k: int = DEFAULT_TOP_K) -> HybridSearchResults:
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        started = perf_counter()
        depth = max(self._options.candidates, top_k)
        bm25 = self._bm25.search(query, profile=profile, top_k=depth)
        bm25_ms = _elapsed_ms(started)
        semantic_ms = None

        if isinstance(self._semantic, EmbeddingUnavailableError):
            reason = f"Semantic index unavailable: {self._semantic}"
        else:
            semantic_started = perf_counter()
            try:
                semantic = self._semantic.search(query, profile=profile, top_k=depth)
            except EmbeddingUnavailableError as error:
                if not self._options.fallback_bm25:
                    raise
                semantic_ms = _elapsed_ms(semantic_started)
                reason = f"Semantic query failed: {error}"
            else:
                semantic_ms = _elapsed_ms(semantic_started)
                fusion_started = perf_counter()
                hits = self._fuse(bm25.hits, semantic.hits, top_k)
                return HybridSearchResults(
                    hits, max(bm25.searched_chunks, semantic.searched_chunks), bm25_ms, semantic_ms,
                    _elapsed_ms(fusion_started), _elapsed_ms(started),
                )

        hits = tuple(
            HybridHit(hit.chunk, hit.score, entry, None) for hit, entry in _ranked(bm25.hits).values()
        )[:top_k]
        return HybridSearchResults(hits, bm25.searched_chunks, bm25_ms, semantic_ms, None, _elapsed_ms(started), reason)

    def _fuse(
        self, bm25: tuple[SearchHit, ...], semantic: tuple[SearchHit, ...], top_k: int,
    ) -> tuple[HybridHit, ...]:
        lexical_ranks = _ranked(bm25)
        semantic_ranks = _ranked(semantic)
        hits = []
        k = self._options.rrf_k
        for chunk_id in lexical_ranks.keys() | semantic_ranks.keys():
            lexical = lexical_ranks.get(chunk_id)
            vector = semantic_ranks.get(chunk_id)
            score = 0.0
            if lexical is not None:
                hit, lexical_entry = lexical
                score += self._options.bm25_weight / (k + lexical_entry.rank)
            else:
                assert vector is not None
                hit = vector[0]
                lexical_entry = None
            semantic_entry = vector[1] if vector is not None else None
            if semantic_entry is not None:
                score += self._options.semantic_weight / (k + semantic_entry.rank)
            hits.append(HybridHit(hit.chunk, score, lexical_entry, semantic_entry))

        hits.sort(key=lambda hit: (-hit.score, hit.chunk.path, hit.chunk.id))
        if (inspector := current_inspection()) is not None:
            inspector.fusion = tuple(hits)
        return tuple(hits[:top_k])


def _ranked(hits: tuple[SearchHit, ...]) -> dict[str, tuple[SearchHit, RankingEntry]]:
    entries = {}
    for rank, hit in enumerate(hits, start=1):
        entries.setdefault(hit.chunk.id, (hit, RankingEntry(rank, hit.score)))
    return entries


def _elapsed_ms(started: float) -> float:
    return (perf_counter() - started) * 1000
