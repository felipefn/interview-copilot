"""Run and report a controlled evaluation from the RAG CLI."""

from __future__ import annotations

import json
from collections.abc import Sequence
from contextlib import ExitStack, closing
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from .evaluation import STRATEGIES, StrategyResult, evaluate_retrievers, load_golden_dataset, validate_references
from .hybrid import HybridRetriever
from .ingestion import ingest_knowledge
from .retrieval import BM25Retriever, Retriever


def run_evaluation(
    *, profile: str, strategy: str, split: str, top_ks: Sequence[int], dataset: Path, output: Path | None,
) -> int:
    if not top_ks or any(k < 1 for k in top_ks):
        raise ValueError("top-k values must be positive integers")
    if output is not None and output.resolve() == dataset.resolve():
        raise ValueError("Choose a JSON report path separate from the golden dataset")
    top_ks = sorted(set(top_ks))
    started = perf_counter()
    questions = tuple(question for question in load_golden_dataset(dataset) if question.profile == profile)
    if not any(split == "all" or question.split == split for question in questions):
        raise ValueError(f"No evaluation questions for profile {profile!r} and split {split!r}")
    corpus = ingest_knowledge(Path("knowledge"), profile=profile)
    validate_references(questions, corpus.chunks)
    lexical = BM25Retriever(corpus.chunks) if strategy != "semantic" else None
    embedding_model = None
    generated = 0
    retrievers: dict[str, Retriever] = {}
    with ExitStack() as stack:
        if strategy in ("bm25", "all"):
            assert lexical is not None
            retrievers["bm25"] = lexical
        if strategy != "bm25":
            from ..config import Settings
            from .embeddings import EmbeddingConfiguration, LMStudioEmbeddingProvider
            from .index import SQLiteIndexStore
            from .semantic import SemanticRetriever

            settings = Settings.from_env()
            configuration = EmbeddingConfiguration.for_lm_studio(settings)
            provider = stack.enter_context(closing(LMStudioEmbeddingProvider(settings)))
            # Warm the client and check dimension changes under the same model ID before timing.
            probe = provider.embed_query("retrieval benchmark warm-up")
            update = SQLiteIndexStore.from_env().update(
                corpus, provider, configuration, scoped=True, expected_dimension=len(probe),
            )
            embedding_model = configuration.model
            generated = update.generated
            semantic = SemanticRetriever(corpus.chunks, provider, document_embeddings=update.embeddings)
            if strategy in ("semantic", "all"):
                retrievers["semantic"] = semantic
            if strategy in ("hybrid", "all"):
                assert lexical is not None
                retrievers["hybrid"] = HybridRetriever(lexical, semantic)
        preparation_ms = (perf_counter() - started) * 1000
        results = evaluate_retrievers(questions, retrievers, profile=profile, split=split, top_ks=top_ks)

    largest_k = top_ks[-1]
    print(f"Profile: {profile} | Split: {split} | Chunks eligible: {len(corpus.chunks)}")
    if embedding_model is not None:
        print(f"Embedding model: {embedding_model} | Document embeddings generated: {generated}")
    print(f"Preparation (excluded from query timings): {preparation_ms:.3f} ms")
    _print_results(results, top_ks)

    if output is not None:
        report = {
            "profile": profile,
            "split": split,
            "dataset": str(dataset),
            "top_k": top_ks,
            "eligible_chunks": len(corpus.chunks),
            "preparation_ms": preparation_ms,
            "embedding_model": embedding_model,
            "document_embeddings_generated": generated,
            "strategies": {
                name: dict(asdict(result), worst_question_ids=[row.question.id for row in result.worst(largest_k)])
                for name, result in results.items()
            },
        }
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        print(f"JSON report: {output}")
    return 0


def _print_results(results: dict[str, StrategyResult], top_ks: Sequence[int]) -> None:
    print("\nQuality scored on covered questions; latency includes all queries (milliseconds).")
    print(
        f"{'Strategy':<10}{'K':>4}{'Hit Rate@K':>12}{'Precision@K':>13}{'Recall@K':>11}"
        f"{'MRR@K':>9}{'nDCG@K':>9}{'P50':>10}{'P95':>10}{'Mean':>10}"
    )
    for k in top_ks:
        for name, result in results.items():
            metrics = result.metrics_at_k[k]
            if metrics is not None:
                quality = (
                    f"{metrics.hit_rate:12.3f}{metrics.precision:13.3f}{metrics.recall:11.3f}"
                    f"{metrics.mrr:9.3f}{metrics.ndcg:9.3f}"
                )
            else:
                quality = f"{'n/a':>12}{'n/a':>13}{'n/a':>11}{'n/a':>9}{'n/a':>9}"
            latency = result.latency
            print(f"{name:<10}{k:4d}{quality}{latency.p50_ms:10.3f}{latency.p95_ms:10.3f}{latency.mean_ms:10.3f}")

    largest_k = top_ks[-1]
    first = next(iter(results.values()))
    print(f"Covered questions: {first.covered_questions} | Insufficient coverage: {first.uncovered_questions}")
    for row in first.questions:
        if row.question.unanswerable:
            print(f"  {row.question.id}  {row.question.question}")
    for name in STRATEGIES:
        if name not in results:
            continue
        result = results[name]
        print(
            f"\n{name}: returned hits for {result.uncovered_with_results}/{result.uncovered_questions}"
            " insufficient-coverage questions."
        )
        print(f"Worst covered questions at K={largest_k}:")
        for row in result.worst(largest_k):
            scores = row.metrics_at_k[largest_k]
            print(f"  {row.question.id}  recall={scores.recall:.3f}  nDCG={scores.ndcg:.3f}  {row.question.question}")
