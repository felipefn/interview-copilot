"""Inspect the local knowledge corpus from the command line."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from .chunking import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP
from .embeddings import EmbeddingError
from .hybrid import HybridHit, HybridOptions, HybridRetriever, HybridSearchResults
from .ingestion import Chunk, ingest_knowledge
from .retrieval import DEFAULT_TOP_K, BM25Retriever, SearchResults

if TYPE_CHECKING:
    from .semantic import SemanticSearchResults


def run_rag(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot rag", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="Read and chunk the Markdown knowledge corpus.")
    ingest.add_argument("--profile", metavar="ID", help="Use the mobile, ai, or hybrid profile (default: all profiles).")
    ingest.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE, metavar="CHARS",
                        help=f"Target chunk size in characters (default: {DEFAULT_CHUNK_SIZE}).")
    ingest.add_argument("--overlap", type=int, default=DEFAULT_OVERLAP, metavar="CHARS",
                        help=f"Maximum overlap in characters (default: {DEFAULT_OVERLAP}).")
    search = commands.add_parser("search", help="Rank Markdown chunks using lexical, semantic, or hybrid search.")
    search.add_argument("query", help="Words or technical identifiers to search for.")
    search.add_argument("--profile", metavar="ID", help="Use the mobile, ai, or hybrid profile (default: all profiles).")
    search.add_argument("--strategy", choices=("bm25", "semantic", "hybrid"), default="bm25",
                        help="Ranking strategy (default: bm25).")
    search.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, metavar="N",
                        help=f"Maximum number of results (default: {DEFAULT_TOP_K}).")
    hybrid_defaults = HybridOptions()
    search.add_argument("--rrf-k", type=int, default=hybrid_defaults.rrf_k,
                        help=f"Hybrid RRF rank constant (default: {hybrid_defaults.rrf_k}).")
    search.add_argument("--bm25-weight", type=float, default=hybrid_defaults.bm25_weight,
                        help=f"Hybrid weight for BM25 (default: {hybrid_defaults.bm25_weight}).")
    search.add_argument("--semantic-weight", type=float, default=hybrid_defaults.semantic_weight,
                        help=f"Hybrid weight for semantic search (default: {hybrid_defaults.semantic_weight}).")
    search.add_argument("--candidates", type=int, default=hybrid_defaults.candidates,
                        help=f"Hybrid candidates per strategy, at least top-k (default: {hybrid_defaults.candidates}).")
    search.add_argument("--fallback-bm25", action="store_true",
                        help="Allow hybrid search to use BM25 if the embedding service is unavailable.")
    options = parser.parse_args(args)

    if options.command == "search":
        try:
            hybrid_options = HybridOptions(
                rrf_k=options.rrf_k, bm25_weight=options.bm25_weight, semantic_weight=options.semantic_weight,
                candidates=options.candidates, fallback_bm25=options.fallback_bm25,
            ) if options.strategy == "hybrid" else None
            if hybrid_options is None and options.fallback_bm25:
                raise ValueError("--fallback-bm25 requires --strategy hybrid")
            return _run_search(options.query, options.profile, options.top_k, options.strategy, hybrid_options)
        except (EmbeddingError, OSError, ValueError) as error:
            search.exit(1, f"{search.prog}: {error}\n")

    try:
        result = ingest_knowledge(Path("knowledge"), profile=options.profile,
                                  chunk_size=options.chunk_size, overlap=options.overlap)
    except (OSError, ValueError) as error:
        ingest.exit(1, f"{ingest.prog}: {error}\n")

    documents = Counter(document.category for document in result.documents)
    chunks = Counter(chunk.category for chunk in result.chunks)
    print(f"Profile: {options.profile or 'all'}")
    print(f"{'Category':<16}{'Documents':>12}{'Chunks':>10}")
    for category in result.categories:
        print(f"{category:<16}{documents[category]:>12}{chunks[category]:>10}")
    print(f"{'Total':<16}{len(result.documents):>12}{len(result.chunks):>10}")
    return 0


def _run_search(
    query: str, profile: str | None, top_k: int, strategy: str, hybrid_options: HybridOptions | None = None,
) -> int:
    if top_k < 1:
        raise ValueError("top_k must be a positive integer")
    corpus = ingest_knowledge(Path("knowledge"), profile=profile)
    timings: tuple[tuple[str, float | None], ...] = ()
    results: SearchResults
    fallback_reason = None
    if hybrid_options is not None:
        hybrid_results, index_ms = _search_hybrid(corpus.chunks, query, profile, top_k, hybrid_options)
        timings = (
            ("Index build", index_ms), ("BM25", hybrid_results.bm25_ms),
            ("Semantic search", hybrid_results.semantic_ms), ("RRF fusion", hybrid_results.rrf_ms),
        )
        results = hybrid_results
        elapsed_ms = hybrid_results.query_ms
        fallback_reason = hybrid_results.fallback_reason
    elif strategy == "semantic":
        semantic_results, index_ms = _search_semantic(corpus.chunks, query, profile, top_k)
        timings = (
            ("Index build", index_ms),
            ("Query embedding", semantic_results.query_embedding_ms),
            ("Similarity", semantic_results.similarity_ms),
        )
        results = semantic_results
        elapsed_ms = semantic_results.query_ms
    else:
        retriever = BM25Retriever(corpus.chunks)
        started = perf_counter()
        results = retriever.search(query, profile=profile, top_k=top_k)
        elapsed_ms = (perf_counter() - started) * 1000

    print(f"Profile: {profile or 'all'}")
    print(f"Chunks searched: {results.searched_chunks}")
    for label, elapsed in timings:
        duration = "n/a" if elapsed is None else f"{elapsed:.3f} ms"
        print(f"{label}: {duration}")
    print(f"Search latency: {elapsed_ms:.3f} ms")
    if fallback_reason is not None:
        print(f"Fallback to BM25: {fallback_reason}")
    if not results.hits:
        print("No matching chunks.")
    for rank, hit in enumerate(results.hits, 1):
        chunk = hit.chunk
        score_label = "Score"
        if isinstance(hit, HybridHit):
            score_label = "BM25 score" if fallback_reason is not None else "RRF score"
        print(f"\n{rank}. {score_label}: {hit.score:.6f}")
        if isinstance(hit, HybridHit):
            if hit.bm25 is not None:
                print(f"BM25: rank {hit.bm25.rank}, score {hit.bm25.score:.6f}")
            if hit.semantic is not None:
                print(f"Semantic: rank {hit.semantic.rank}, score {hit.semantic.score:.6f}")
        print(f"Title: {chunk.title}")
        print(f"Section: {chunk.section or '(none)'}")
        print(f"Category: {chunk.category}")
        print(f"Source: {chunk.source}")
        if isinstance(hit, HybridHit):
            print(f"Path: {chunk.path}")
            print(f"Chunk ID: {chunk.id}")
            print(f"Profiles: {', '.join(chunk.profiles)}")
            if chunk.version is not None:
                print(f"Version: {chunk.version}")
        print(f"\n{chunk.content}")
    return 0


def _search_semantic(
    chunks: Sequence[Chunk], query: str, profile: str | None, top_k: int,
) -> tuple[SemanticSearchResults, float]:
    from ..config import Settings
    from .embeddings import LMStudioEmbeddingProvider
    from .semantic import SemanticRetriever, SemanticSearchResults

    if not chunks or not query.strip():
        return SemanticSearchResults((), len(chunks), 0.0, 0.0, 0.0), 0.0

    with closing(LMStudioEmbeddingProvider(Settings.from_env())) as provider:
        started = perf_counter()
        retriever = SemanticRetriever(chunks, provider)
        index_ms = (perf_counter() - started) * 1000
        return retriever.search(query, profile=profile, top_k=top_k), index_ms


def _search_hybrid(
    chunks: Sequence[Chunk], query: str, profile: str | None, top_k: int, options: HybridOptions,
) -> tuple[HybridSearchResults, float]:
    from ..config import Settings
    from .embeddings import LMStudioEmbeddingProvider

    if not chunks or not query.strip():
        return HybridSearchResults((), len(chunks), None, None, None, 0.0), 0.0

    with closing(LMStudioEmbeddingProvider(Settings.from_env())) as provider:
        started = perf_counter()
        retriever = HybridRetriever.from_chunks(chunks, provider, options)
        index_ms = (perf_counter() - started) * 1000
        return retriever.search(query, profile=profile, top_k=top_k), index_ms
