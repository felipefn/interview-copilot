"""Inspect the local knowledge corpus from the command line."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from time import perf_counter

from ..answer_presentation import AnswerPresentation, EnglishLevel, add_presentation_arguments
from ..llm.cloud import CloudSharing, add_cloud_arguments
from .chunking import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP
from .context import DEFAULT_CONTEXT_BUDGET
from .embeddings import EmbeddingConfiguration, EmbeddingError
from .evaluation import DEFAULT_DATASET, SPLITS, STRATEGIES
from .hybrid import HybridHit, HybridOptions, HybridSearchResults
from .index import SQLiteIndexStore
from .ingestion import ingest_knowledge
from .professional import DEFAULT_PROFESSIONAL_BUDGET
from .retrieval import DEFAULT_TOP_K, BM25Retriever, SearchResults
from .search import search_embedded
from .token_count import DEFAULT_ESTIMATE_BYTES_PER_TOKEN


def run_rag(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot rag", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="Read and chunk the Markdown knowledge corpus.")
    ingest.add_argument("--profile", metavar="ID", help="Use the mobile, ai, or hybrid profile (default: all profiles).")
    ingest.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE, metavar="CHARS",
                        help=f"Target chunk size in characters (default: {DEFAULT_CHUNK_SIZE}).")
    ingest.add_argument("--overlap", type=int, default=DEFAULT_OVERLAP, metavar="CHARS",
                        help=f"Maximum overlap in characters (default: {DEFAULT_OVERLAP}).")
    index = commands.add_parser("index", help="Update or inspect the shared SQLite knowledge index.")
    index.add_argument("--profile", metavar="ID", help="Update the categories for the mobile, ai, or hybrid profile.")
    index_mode = index.add_mutually_exclusive_group()
    index_mode.add_argument("--rebuild", action="store_true", help="Regenerate all embeddings in the selected scope.")
    index_mode.add_argument("--status", action="store_true", help="Show the current state of the shared index.")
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
    evaluate = commands.add_parser("evaluate", help="Compare retrievers against the labeled golden dataset.")
    evaluate.add_argument("--profile", required=True, metavar="ID", help="Use the mobile, ai, or hybrid profile.")
    evaluate.add_argument("--strategy", choices=("all", *STRATEGIES), default="all")
    evaluate.add_argument("--split", choices=SPLITS, default="dev", help="Evaluate dev or reserved final questions.")
    evaluate.add_argument("--top-k", action="extend", nargs="+", type=int, metavar="K",
                          help=f"One or more rank cutoffs (default: {DEFAULT_TOP_K}).")
    evaluate.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, metavar="PATH")
    evaluate.add_argument("--output", type=Path, metavar="PATH", help="Write aggregate and per-question results as JSON.")
    generation = commands.add_parser("evaluate-generation", help="Run the four-model/RAG generation matrix.")
    generation.add_argument("--split", choices=SPLITS, default="dev", help="Use dev or reserved final questions.")
    generation.add_argument("--dataset", type=Path, metavar="PATH", help="Override the generation golden dataset.")
    generation.add_argument("--output", type=Path, metavar="DIRECTORY", help="Store or resume the generation matrix.")
    generation.add_argument("--ratings", type=Path, metavar="PATH", help="Score submitted rubric ratings offline.")
    answer = commands.add_parser("answer", help="Stream an interview answer with optional retrieved evidence.")
    add_presentation_arguments(answer)
    add_cloud_arguments(answer)
    answer.add_argument("question", help="Interview question in English.")
    answer.add_argument("--profile", required=True, metavar="ID", help="Use the mobile, ai, or hybrid profile.")
    answer.add_argument("--strategy", choices=STRATEGIES, help="Override the profile's default retrieval strategy.")
    answer.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, metavar="K")
    answer.add_argument("--context-budget", type=int, default=DEFAULT_CONTEXT_BUDGET, metavar="TOKENS",
                        help=f"Limit the serialized evidence block (default: {DEFAULT_CONTEXT_BUDGET}).")
    answer.add_argument("--context-window", type=int, metavar="TOKENS",
                        help="Cap the loaded model's window, or supply it when automatic discovery is unavailable.")
    answer.add_argument("--estimate-bytes-per-token", type=float, default=DEFAULT_ESTIMATE_BYTES_PER_TOKEN,
                        help="Calibrate the fallback estimate used when the local tokenizer is unavailable.")
    answer.add_argument("--output-json", type=Path, metavar="PATH", help="Save the answer, sources, and metrics as JSON.")
    answer.add_argument("--inspect", action="store_true", help="Collect detailed diagnostics in memory for this generation.")
    answer.add_argument("--inspect-json", type=Path, metavar="NEW_PATH",
                        help="Export private Answer Inspector data to a new JSON file.")
    answer.add_argument("--no-rag", action="store_true", help="Generate for the same profile without technical retrieval.")
    answer.add_argument("--candidate", type=Path, metavar="TOML", help="Use a local file of confirmed professional records.")
    answer.add_argument("--job-description", type=Path, metavar="FILE", help="Prioritize candidates using a local job description.")
    answer.add_argument("--professional-budget", type=int, default=DEFAULT_PROFESSIONAL_BUDGET, metavar="TOKENS",
                        help=f"Limit the professional evidence block (default: {DEFAULT_PROFESSIONAL_BUDGET}).")
    professional = commands.add_parser("professional", help="Manage local sources for professional context.")
    professional_commands = professional.add_subparsers(dest="professional_command", required=True)
    resume = professional_commands.add_parser("import-cv", help="Copy a Markdown or text résumé into private local storage.")
    resume.add_argument("file", type=Path, metavar="FILE")
    options = parser.parse_args(args)

    if options.command == "professional":
        from .professional import import_resume

        try:
            path = import_resume(options.file)
        except (OSError, ValueError) as error:
            resume.exit(1, f"{resume.prog}: {error}\n")
        print(f"Imported résumé: {path}")
        print(f"Résumé reference for TOML: {path.name}")
        return 0

    if options.command == "search":
        try:
            hybrid_options = HybridOptions(
                rrf_k=options.rrf_k, bm25_weight=options.bm25_weight, semantic_weight=options.semantic_weight,
                candidates=options.candidates, fallback_bm25=options.fallback_bm25,
            ) if options.strategy == "hybrid" else None
            if hybrid_options is None and options.fallback_bm25:
                raise ValueError("--fallback-bm25 requires --strategy hybrid")
            return _run_search(options.query, options.profile, options.top_k, options.strategy, hybrid_options)
        except (EmbeddingError, OSError, ValueError, sqlite3.Error) as error:
            search.exit(1, f"{search.prog}: {error}\n")

    if options.command == "index":
        try:
            return _run_index(options.profile, rebuild=options.rebuild, status_only=options.status)
        except (EmbeddingError, OSError, ValueError, sqlite3.Error) as error:
            index.exit(1, f"{index.prog}: {error}\n")

    if options.command == "evaluate":
        from .evaluation_cli import run_evaluation

        try:
            return run_evaluation(
                profile=options.profile, strategy=options.strategy, split=options.split,
                top_ks=options.top_k or (DEFAULT_TOP_K,), dataset=options.dataset, output=options.output,
            )
        except (EmbeddingError, OSError, ValueError, sqlite3.Error) as error:
            evaluate.exit(1, f"{evaluate.prog}: {error}\n")

    if options.command == "answer":
        from ..llm.client import LLMError
        from .answer import run_answer

        try:
            if options.inspect_json is not None:
                from .inspection import EXPORT_WARNING

                print(EXPORT_WARNING, file=sys.stderr, flush=True)
            return run_answer(
                options.question, profile=options.profile, strategy=options.strategy,
                top_k=options.top_k, budget=options.context_budget, no_rag=options.no_rag,
                context_window=options.context_window, estimate_bytes_per_token=options.estimate_bytes_per_token,
                output_json=options.output_json, candidate_path=options.candidate, job_path=options.job_description,
                professional_budget=options.professional_budget, inspect=options.inspect, inspect_json=options.inspect_json,
                sharing=CloudSharing.from_args(options),
                presentation=AnswerPresentation(options.answer_style, EnglishLevel(options.english_level),
                                                options.technical_depth, options.interview_type),
            )
        except LLMError as error:
            hint = f"\n{error.hint}" if error.hint else ""
            answer.exit(1, f"\n{answer.prog}: {error.message}{hint}\n")
        except (OSError, ValueError) as error:
            answer.exit(1, f"{answer.prog}: {error}\n")
        except KeyboardInterrupt:
            answer.exit(130, "\nInterrupted.\n")

    if options.command == "evaluate-generation":
        from ..llm.client import LLMError
        from .generation_eval import GENERATION_DATASET, run_generation_evaluation, score_generation_evaluation

        dataset = options.dataset or GENERATION_DATASET
        output = options.output or Path(".cache/rag") / f"generation-eval-{options.split}"
        try:
            if options.ratings is not None:
                return score_generation_evaluation(dataset, output, options.ratings)
            return run_generation_evaluation(dataset, output, options.split)
        except (LLMError, OSError, ValueError) as error:
            generation.exit(1, f"{generation.prog}: {error}\n")
        except KeyboardInterrupt:
            generation.exit(130, "\nInterrupted. Completed generations are saved.\n")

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


def _run_index(profile: str | None, *, rebuild: bool, status_only: bool) -> int:
    from ..config import Settings
    from .embeddings import LMStudioEmbeddingProvider

    store = SQLiteIndexStore.from_env()
    if not status_only:
        started = perf_counter()
        corpus = ingest_knowledge(Path("knowledge"), profile=profile)
        settings = Settings.from_env()
        configuration = EmbeddingConfiguration.for_lm_studio(settings)
        with closing(LMStudioEmbeddingProvider(settings)) as provider:
            update = store.update(corpus, provider, configuration, scoped=profile is not None, rebuild=rebuild)
        print(f"Profile: {profile or 'all'}")
        print(f"Embedding model: {configuration.model}")
        print(f"New chunks: {update.new}")
        print(f"Changed chunks: {update.changed}")
        print(f"Reused chunks: {update.reused}")
        print(f"Removed chunks: {update.removed}")
        print(f"Embeddings generated: {update.generated}")
        print(f"Indexing time: {(perf_counter() - started) * 1000:.3f} ms")

    status = store.status()
    print(f"Index path: {store.path}")
    print(f"Total documents: {status.documents}")
    print(f"Total chunks: {status.chunks}")
    print(f"Stored embeddings: {status.embeddings}")
    print(f"Indexed models: {', '.join(status.models) or '(none)'}")
    print(f"Index size: {status.size_bytes} bytes")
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
    if strategy in ("semantic", "hybrid"):
        embedded_results, index_ms = search_embedded(corpus, query, profile, top_k, hybrid_options)
        results = embedded_results
        elapsed_ms = embedded_results.query_ms
        if isinstance(embedded_results, HybridSearchResults):
            timings = (
                ("Index build", index_ms), ("BM25", embedded_results.bm25_ms),
                ("Semantic search", embedded_results.semantic_ms), ("RRF fusion", embedded_results.rrf_ms),
            )
            fallback_reason = embedded_results.fallback_reason
        else:
            timings = (
                ("Index build", index_ms), ("Query embedding", embedded_results.query_embedding_ms),
                ("Similarity", embedded_results.similarity_ms),
            )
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
