import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx2

from interview_copilot.config import Settings
from interview_copilot.main import main
from interview_copilot.rag.embeddings import EmbeddingError, EmbeddingUnavailableError, LMStudioEmbeddingProvider
from interview_copilot.rag.hybrid import HybridOptions, HybridRetriever, RankingEntry
from interview_copilot.rag.ingestion import Chunk, Document, IngestionResult
from interview_copilot.rag.retrieval import BM25Retriever, Retriever, SearchHit, SearchResults


def make_chunk(chunk_id, *, path=None, content="flutter", profiles=("mobile", "ai", "hybrid")):
    return Chunk(
        path=path or f"technical/shared/{chunk_id}.md", title=chunk_id, category="shared", source="test source",
        version="1", profiles=profiles, id=chunk_id, content=content, section="Guide > Setup",
    )


class FixedRanking:
    def __init__(self, hits=(), error=None):
        self.hits = hits
        self.error = error
        self.calls = []

    def search(self, query, *, profile=None, top_k=5):
        self.calls.append((query, profile, top_k))
        if self.error is not None:
            raise self.error
        eligible = tuple(hit for hit in self.hits if profile is None or profile in hit.chunk.profiles)
        return SearchResults(eligible[:top_k], len(eligible))


class MockEmbeddings:
    def __init__(self, vectors=(), *, index_error=None, query_error=None):
        self.vectors = vectors
        self.index_error = index_error
        self.query_error = query_error
        self.documents = []
        self.queries = []
        self.closed = False

    def embed_documents(self, texts):
        self.documents.append(tuple(texts))
        if self.index_error is not None:
            raise self.index_error
        return self.vectors

    def embed_query(self, query):
        self.queries.append(query)
        if self.query_error is not None:
            raise self.query_error
        return (1.0, 0.0)

    def close(self):
        self.closed = True


class HybridRankingTests(unittest.TestCase):
    def test_rrf_combines_original_ranks_and_deduplicates_by_id(self):
        a, b, c = (make_chunk(name) for name in "abc")
        lexical = FixedRanking((SearchHit(a, 100.0), SearchHit(a, 99.0), SearchHit(b, 5.0)))
        semantic = FixedRanking((SearchHit(b, 0.9), SearchHit(c, 0.8)))
        retriever: Retriever = HybridRetriever(lexical, semantic)
        result = retriever.search("flutter")

        self.assertEqual(tuple(hit.chunk for hit in result.hits), (b, a, c))
        self.assertAlmostEqual(result.hits[0].score, 1 / 63 + 1 / 61)
        self.assertAlmostEqual(result.hits[1].score, 1 / 61)
        self.assertAlmostEqual(result.hits[2].score, 1 / 62)
        self.assertEqual(result.hits[0].bm25, RankingEntry(3, 5.0))
        self.assertEqual(result.hits[0].semantic, RankingEntry(1, 0.9))
        self.assertIsNone(result.hits[1].semantic)
        self.assertIsNone(result.hits[2].bm25)

    def test_weights_and_rank_constant_change_the_fusion(self):
        a, b = (make_chunk(name) for name in "ab")
        lexical = FixedRanking((SearchHit(a, 9.0), SearchHit(b, 5.0)))
        semantic = FixedRanking((SearchHit(b, 0.5), SearchHit(a, 0.4)))
        options = HybridOptions(rrf_k=0, bm25_weight=0.5, semantic_weight=2.0)
        hits = HybridRetriever(lexical, semantic, options).search("flutter").hits
        self.assertEqual(tuple(hit.chunk for hit in hits), (b, a))
        self.assertAlmostEqual(hits[0].score, 0.5 / 2 + 2.0)
        self.assertAlmostEqual(hits[1].score, 0.5 + 2.0 / 2)

    def test_profile_and_candidate_depth_are_forwarded_before_fusion(self):
        chunks = tuple(make_chunk(str(i), profiles=("mobile", "hybrid")) for i in range(6))
        lexical = FixedRanking(tuple(SearchHit(chunk, 10.0 - i) for i, chunk in enumerate(chunks)))
        only_ai = make_chunk("excluded", profiles=("ai", "hybrid"))
        semantic = FixedRanking((SearchHit(only_ai, 1.0),) + tuple(SearchHit(chunk, 0.5) for chunk in chunks))
        small = HybridRetriever(lexical, semantic, HybridOptions(candidates=2))
        result = small.search("flutter", profile="mobile", top_k=5)
        self.assertEqual(len(result.hits), 5)
        self.assertEqual(result.searched_chunks, 6)
        self.assertEqual(result.hits[0].semantic.rank, 1)
        self.assertTrue(all("mobile" in hit.chunk.profiles for hit in result.hits))
        self.assertEqual(lexical.calls[-1], ("flutter", "mobile", 5))
        self.assertEqual(semantic.calls[-1], ("flutter", "mobile", 5))
        large = HybridRetriever(lexical, semantic, HybridOptions(candidates=10))
        self.assertEqual(len(large.search("flutter", top_k=2).hits), 2)
        self.assertEqual(lexical.calls[-1][-1], 10)
        self.assertEqual(semantic.calls[-1][-1], 10)

    def test_ties_use_path_then_id(self):
        z = make_chunk("a", path="z.md")
        a = make_chunk("b", path="a.md")
        for lexical, semantic in ((z, a), (a, z)):
            result = HybridRetriever(
                FixedRanking((SearchHit(lexical, 100.0),)), FixedRanking((SearchHit(semantic, 0.1),)),
            ).search("flutter")
            self.assertEqual(tuple(hit.chunk for hit in result.hits), (a, z))
        same_path = make_chunk("a", path="a.md")
        result = HybridRetriever(
            FixedRanking((SearchHit(a, 3.0),)), FixedRanking((SearchHit(same_path, 0.2),)),
        ).search("flutter")
        self.assertEqual(tuple(hit.chunk for hit in result.hits), (same_path, a))

    def test_empty_and_one_sided_rankings_are_not_fallbacks(self):
        empty = FixedRanking()
        one = FixedRanking((SearchHit(make_chunk("one"), 0.5),))
        self.assertEqual(HybridRetriever(empty, empty).search("flutter").hits, ())
        for lexical, semantic in ((empty, one), (one, empty)):
            result = HybridRetriever(lexical, semantic).search("flutter")
            self.assertIsNone(result.fallback_reason)
            self.assertAlmostEqual(result.hits[0].score, 1 / 61)

    def test_invalid_fusion_parameters_are_rejected(self):
        for arguments in ({"rrf_k": -1}, {"candidates": 0}, {"bm25_weight": 0}, {"semantic_weight": float("nan")}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                HybridOptions(**arguments)
        with self.assertRaises(ValueError):
            HybridRetriever(FixedRanking(), FixedRanking()).search("flutter", top_k=0)


class HybridEmbeddingTests(unittest.TestCase):
    def test_reuses_document_embeddings_across_queries_and_profiles(self):
        shared = make_chunk("shared")
        mobile = make_chunk("mobile", profiles=("mobile", "hybrid"))
        ai = make_chunk("ai", profiles=("ai", "hybrid"))
        provider = MockEmbeddings(((1.0, 0.0), (0.6, 0.8), (0.0, 1.0)))
        retriever = HybridRetriever.from_chunks((shared, mobile, ai), provider)
        for profile in ("mobile", "ai", "hybrid"):
            result = retriever.search("flutter", profile=profile)
            self.assertTrue(result.hits)
            self.assertTrue(all(profile in hit.chunk.profiles for hit in result.hits))
            self.assertGreaterEqual(result.query_ms, result.semantic_ms)
        self.assertEqual(len(provider.documents), 1)
        self.assertEqual(len(provider.documents[0]), 3)
        self.assertEqual(provider.queries, ["flutter"] * 3)

    def test_index_and_query_failures_fall_back_only_when_enabled(self):
        chunks = (make_chunk("flutter"),)
        lexical_hit = BM25Retriever(chunks).search("flutter").hits[0]
        for index_step in (True, False):
            with self.subTest(index_step=index_step):
                error = EmbeddingUnavailableError("provider offline")
                provider = MockEmbeddings(
                    ((1.0, 0.0),), index_error=error if index_step else None,
                    query_error=None if index_step else error,
                )
                with self.assertRaises(EmbeddingUnavailableError):
                    HybridRetriever.from_chunks(chunks, provider).search("flutter")
                result = HybridRetriever.from_chunks(chunks, provider, HybridOptions(fallback_bm25=True)).search("flutter")
                self.assertEqual(result.hits[0].chunk, lexical_hit.chunk)
                self.assertEqual(result.hits[0].score, lexical_hit.score)
                self.assertIsNone(result.hits[0].semantic)
                self.assertIn("provider offline", result.fallback_reason)
                self.assertIsNone(result.rrf_ms)
                self.assertEqual(result.semantic_ms is None, index_step)

    def test_invalid_embeddings_are_not_an_availability_fallback(self):
        options = HybridOptions(fallback_bm25=True)
        with self.assertRaisesRegex(EmbeddingError, "finite"):
            HybridRetriever.from_chunks((make_chunk("one"),), MockEmbeddings(((float("nan"), 0.0),)), options)

    def test_http_service_failure_is_distinguished_from_invalid_request(self):
        settings = Settings("http://localhost:1234/v1", "unused", "lm-studio", 0.4, 384, 5, 120, 0, False)
        for status, error_type in ((503, EmbeddingUnavailableError), (400, EmbeddingError)):
            with self.subTest(status=status):
                provider = LMStudioEmbeddingProvider(settings, transport=httpx2.MockTransport(
                    lambda request: httpx2.Response(status, json={"error": {"message": "test error"}}),
                ))
                try:
                    with self.assertRaisesRegex(error_type, f"HTTP {status}") as raised:
                        provider.embed_query("flutter")
                    self.assertIs(type(raised.exception), error_type)
                finally:
                    provider.close()


class HybridCLITests(unittest.TestCase):
    def test_hybrid_cli_reports_timings_ranks_and_fallback(self):
        chunk = make_chunk("flutter")
        document = Document(chunk.path, chunk.title, chunk.category, chunk.source, chunk.version, chunk.profiles)
        corpus = IngestionResult((document,), (chunk,), ("shared",))
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                provider = MockEmbeddings(((1.0, 0.0),), index_error=EmbeddingUnavailableError("mock offline") if fallback else None)
                argv = ["interview-copilot", "rag", "search", "flutter", "--profile", "mobile", "--strategy", "hybrid", "--top-k", "1"]
                if fallback:
                    argv.append("--fallback-bm25")
                output = io.StringIO()
                with (
                    tempfile.TemporaryDirectory() as workdir,
                    patch.dict(os.environ, {"IC_RAG_INDEX_PATH": str(Path(workdir) / "index.sqlite3")}),
                    patch.object(sys, "argv", argv),
                    patch("interview_copilot.rag.cli.ingest_knowledge", return_value=corpus),
                    patch("interview_copilot.rag.embeddings.LMStudioEmbeddingProvider", return_value=provider),
                    redirect_stdout(output), redirect_stderr(io.StringIO()),
                ):
                    with self.assertRaises(SystemExit) as stopped:
                        main()
                self.assertEqual(stopped.exception.code, 0)
                report = output.getvalue()
                for label in ("Profile: mobile", "BM25:", "Semantic search:", "RRF fusion:", "Search latency:"):
                    self.assertIn(label, report)
                self.assertIn("BM25: rank 1, score", report)
                self.assertIn("Source: test source", report)
                self.assertIn("Chunk ID: flutter", report)
                self.assertIn("Path: technical/shared/flutter.md", report)
                self.assertIn("Fallback to BM25: Semantic index unavailable: mock offline" if fallback else "Semantic: rank 1, score", report)
                self.assertIn("1. BM25 score:" if fallback else "1. RRF score:", report)
                self.assertTrue(provider.closed)
