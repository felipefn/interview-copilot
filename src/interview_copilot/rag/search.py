"""Shared execution of semantic and hybrid search with the persistent index."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from ..config import Settings
from .embeddings import (
    EmbeddingConfiguration,
    EmbeddingError,
    EmbeddingProvider,
    EmbeddingUnavailableError,
    QueryEmbeddingDimensionError,
)
from .hybrid import HybridOptions, HybridRetriever, HybridSearchResults
from .index import SQLiteIndexStore
from .ingestion import IngestionResult, ingest_knowledge
from .retrieval import BM25Retriever, Retriever, SearchHit

if TYPE_CHECKING:
    from .semantic import SemanticRetriever, SemanticSearchResults


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    strategy: str
    hits: tuple[SearchHit, ...] = ()
    fallback_reason: str | None = None


@dataclass(frozen=True, slots=True)
class RetrievalSession:
    """Keep rankings backed by the same corpus for an entire live session."""

    profile: str
    strategy: str
    retriever: Retriever
    bm25: BM25Retriever
    fallback_reason: str | None = None

    def search(self, query: str, *, top_k: int) -> RetrievalResult:
        try:
            results = self.retriever.search(query, profile=self.profile, top_k=top_k)
        except (EmbeddingError, OSError, sqlite3.Error) as error:
            if self.retriever is self.bm25:
                raise
            results = self.bm25.search(query, profile=self.profile, top_k=top_k)
            return RetrievalResult("bm25", results.hits, str(error))
        return RetrievalResult(self.strategy, results.hits, self.fallback_reason)


def technical_corpus(corpus: IngestionResult) -> IngestionResult:
    """Keep candidate evidence outside the technical ranking and document index."""
    return replace(
        corpus, chunks=tuple(chunk for chunk in corpus.chunks if chunk.category != "professional"),
        documents=tuple(doc for doc in corpus.documents if doc.category != "professional"),
        categories=tuple(category for category in corpus.categories if category != "professional"),
    )


def ingest_technical_knowledge(root: Path, *, profile: str) -> IngestionResult:
    return technical_corpus(ingest_knowledge(root, profile=profile))


@contextmanager
def open_retrieval_session(
    corpus: IngestionResult, *, profile: str, strategy: str, settings: Settings,
) -> Iterator[RetrievalSession]:
    """Prepare indices before capture and retain the query embedding provider until shutdown."""
    from .embeddings import LMStudioEmbeddingProvider

    if strategy not in ("bm25", "semantic", "hybrid"):
        raise ValueError(f"Unknown retrieval strategy {strategy!r}")

    bm25 = BM25Retriever(corpus.chunks)
    if strategy == "bm25" or not corpus.chunks:
        yield RetrievalSession(profile, strategy, bm25, bm25)
        return

    with ExitStack() as stack:
        try:
            provider = stack.enter_context(closing(LMStudioEmbeddingProvider(settings)))
            # Check the model before reading SQLite so a changed embedding dimension
            # can refresh the persisted index once, before the live session starts.
            dimension = len(provider.embed_query("technical knowledge"))
            if not dimension:
                raise EmbeddingError("Embedding provider returned an empty probe vector")
            semantic = _build_indexed_semantic(
                corpus, provider, EmbeddingConfiguration.for_lm_studio(settings), SQLiteIndexStore.from_env(),
                scoped=True, expected_dimension=dimension,
            )
        except (EmbeddingError, OSError, sqlite3.Error, ValueError) as error:
            stack.close()
            yield RetrievalSession(profile, "bm25", bm25, bm25, str(error))
        else:
            retriever = HybridRetriever(bm25, semantic) if strategy == "hybrid" else semantic
            yield RetrievalSession(profile, strategy, retriever, bm25)


def _build_indexed_semantic(
    corpus: IngestionResult, provider: EmbeddingProvider, configuration: EmbeddingConfiguration,
    store: SQLiteIndexStore, *, scoped: bool, expected_dimension: int | None,
) -> SemanticRetriever:
    from .semantic import SemanticRetriever

    update = store.update(
        corpus, provider, configuration, scoped=scoped, expected_dimension=expected_dimension,
    )
    return SemanticRetriever(corpus.chunks, provider, document_embeddings=update.embeddings)


def search_embedded(
    corpus: IngestionResult, query: str, profile: str | None, top_k: int, options: HybridOptions | None, *,
    settings: Settings | None = None,
) -> tuple[SemanticSearchResults | HybridSearchResults, float]:
    from .embeddings import LMStudioEmbeddingProvider
    from .semantic import SemanticRetriever, SemanticSearchResults

    if not query.strip():
        if options is not None:
            return HybridSearchResults((), len(corpus.chunks), None, None, None, 0.0), 0.0
        return SemanticSearchResults((), len(corpus.chunks), 0.0, 0.0, 0.0), 0.0

    settings = settings or Settings.from_env()
    store = SQLiteIndexStore.from_env()
    configuration = EmbeddingConfiguration.for_lm_studio(settings)
    expected_dimension = None
    started = perf_counter()
    bm25 = BM25Retriever(corpus.chunks) if options is not None else None
    index_ms = (perf_counter() - started) * 1000
    with closing(LMStudioEmbeddingProvider(settings)) as provider:
        while True:
            started = perf_counter()
            semantic: Retriever | EmbeddingUnavailableError
            try:
                semantic = _build_indexed_semantic(
                    corpus, provider, configuration, store,
                    scoped=profile is not None, expected_dimension=expected_dimension,
                )
            except EmbeddingUnavailableError as error:
                if options is None or not options.fallback_bm25:
                    raise
                semantic = error
            index_ms += (perf_counter() - started) * 1000
            try:
                if options is not None and bm25 is not None:
                    hybrid = HybridRetriever(bm25, semantic, options)
                    return hybrid.search(query, profile=profile, top_k=top_k), index_ms
                assert isinstance(semantic, SemanticRetriever)
                return semantic.search(query, profile=profile, top_k=top_k), index_ms
            except QueryEmbeddingDimensionError as error:
                # The server may have replaced a model under the same ID since indexing.
                if expected_dimension is not None:
                    raise
                expected_dimension = error.actual
