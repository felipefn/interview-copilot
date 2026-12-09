"""Inspect the local knowledge corpus from the command line."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter

from .chunking import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP
from .ingestion import ingest_knowledge
from .retrieval import DEFAULT_TOP_K, BM25Retriever


def run_rag(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot rag", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="Read and chunk the Markdown knowledge corpus.")
    ingest.add_argument("--profile", metavar="ID", help="Use the mobile, ai, or hybrid profile (default: all profiles).")
    ingest.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE, metavar="CHARS",
                        help=f"Target chunk size in characters (default: {DEFAULT_CHUNK_SIZE}).")
    ingest.add_argument("--overlap", type=int, default=DEFAULT_OVERLAP, metavar="CHARS",
                        help=f"Maximum overlap in characters (default: {DEFAULT_OVERLAP}).")
    search = commands.add_parser("search", help="Rank Markdown chunks using BM25.")
    search.add_argument("query", help="Words or technical identifiers to search for.")
    search.add_argument("--profile", metavar="ID", help="Use the mobile, ai, or hybrid profile (default: all profiles).")
    search.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, metavar="N",
                        help=f"Maximum number of results (default: {DEFAULT_TOP_K}).")
    options = parser.parse_args(args)

    if options.command == "search":
        try:
            return _run_search(options.query, options.profile, options.top_k)
        except (OSError, ValueError) as error:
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


def _run_search(query: str, profile: str | None, top_k: int) -> int:
    corpus = ingest_knowledge(Path("knowledge"), profile=profile)
    retriever = BM25Retriever(corpus.chunks)
    started = perf_counter()
    results = retriever.search(query, profile=profile, top_k=top_k)
    elapsed_ms = (perf_counter() - started) * 1000

    print(f"Profile: {profile or 'all'}")
    print(f"Chunks searched: {results.searched_chunks}")
    print(f"Search latency: {elapsed_ms:.3f} ms")
    if not results.hits:
        print("No matching chunks.")
    for rank, hit in enumerate(results.hits, 1):
        chunk = hit.chunk
        print(f"\n{rank}. Score: {hit.score:.6f}")
        print(f"Title: {chunk.title}")
        print(f"Section: {chunk.section or '(none)'}")
        print(f"Category: {chunk.category}")
        print(f"Source: {chunk.source}")
        print(f"\n{chunk.content}")
    return 0
