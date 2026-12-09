import io
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import chdir, closing, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx2

from interview_copilot.config import Settings
from interview_copilot.main import main
from interview_copilot.rag.embeddings import EmbeddingError, EmbeddingProvider, LMStudioEmbeddingProvider
from interview_copilot.rag.ingestion import Chunk, ingest_knowledge
from interview_copilot.rag.retrieval import Retriever
from interview_copilot.rag.semantic import SemanticRetriever, SemanticSearchResults


TESTS_DIR = Path(__file__).resolve().parent
KNOWLEDGE_FIXTURES = TESTS_DIR / "fixtures" / "rag" / "knowledge"
PROJECT_PROFILES = TESTS_DIR.parent / "knowledge" / "profiles"


def embedding_settings(**overrides):
    settings = Settings(
        base_url="http://lmstudio.test:1234/api/v1/",
        model="chat-model",
        api_key="local-token",
        temperature=0.4,
        max_tokens=384,
        connect_timeout=5,
        read_timeout=20,
        max_retries=0,
        disable_thinking=True,
    )
    return replace(settings, **overrides)


def make_chunk(chunk_id, *, path=None, profiles=("hybrid", "mobile")):
    return Chunk(
        path=path or f"technical/mobile/{chunk_id}.md",
        title=f"Title {chunk_id}",
        category="mobile",
        source=f"fixture://{chunk_id}",
        version="1",
        profiles=profiles,
        id=chunk_id,
        content=f"Body {chunk_id}",
        section=f"Section {chunk_id}",
    )


class RecordingProvider:
    def __init__(self, documents, query=(1.0, 0.0)):
        self.documents = documents
        self.query = query
        self.document_batches = []
        self.queries = []
        self.closed = False

    def embed_documents(self, texts):
        self.document_batches.append(tuple(texts))
        return self.documents

    def embed_query(self, text):
        self.queries.append(text)
        return self.query

    def close(self):
        self.closed = True


class EmbeddingConfigurationTests(unittest.TestCase):
    def test_embedding_model_and_batch_defaults_support_env_overrides(self):
        with tempfile.TemporaryDirectory() as workdir:
            config = Path(workdir) / "missing.toml"
            with patch.dict(os.environ, {}, clear=True):
                settings = Settings.from_env(config)
                self.assertEqual(settings.embedding_model, "text-embedding-nomic-embed-text-v1.5")
                self.assertEqual(settings.embedding_batch_size, 16)
            with patch.dict(os.environ, {"IC_EMBEDDING_MODEL": "custom", "IC_EMBEDDING_BATCH_SIZE": "3"}, clear=True):
                settings = Settings.from_env(config)
                self.assertEqual(settings.embedding_model, "custom")
                self.assertEqual(settings.embedding_batch_size, 3)


class LMStudioEmbeddingProviderTests(unittest.TestCase):
    def test_openai_compatible_batches_nomic_prefixes_and_reordered_results(self):
        settings = embedding_settings(embedding_batch_size=2)
        vectors = {
            "search_document: Alpha": [1.0, 2.0],
            "search_document: Béta": [3.0, 4.0],
            "search_document: Gamma": [5.0, 6.0],
            "search_query: flutter lifecycle": [7.0, 8.0],
        }
        inputs = []

        def respond(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), "http://lmstudio.test:1234/v1/embeddings")
            self.assertEqual(request.headers["Authorization"], "Bearer local-token")
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], settings.embedding_model)
            texts = payload["input"]
            inputs.append(texts)
            data = [{"index": index, "embedding": vectors[text]} for index, text in enumerate(texts)]
            return httpx2.Response(200, json={"data": data[::-1]})

        with closing(LMStudioEmbeddingProvider(settings, transport=httpx2.MockTransport(respond))) as provider:
            self.assertEqual([list(vector) for vector in provider.embed_documents(("Alpha", "Béta", "Gamma"))], [
                [1.0, 2.0], [3.0, 4.0], [5.0, 6.0],
            ])
            self.assertEqual(list(provider.embed_query("flutter lifecycle")), [7.0, 8.0])

        self.assertEqual(inputs, [
            ["search_document: Alpha", "search_document: Béta"],
            ["search_document: Gamma"],
            ["search_query: flutter lifecycle"],
        ])

    def test_non_nomic_model_receives_plain_text_and_empty_documents_skip_http(self):
        inputs = []

        def respond(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], "custom-model")
            inputs.append(payload["input"])
            return httpx2.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 2.0]}]})

        settings = embedding_settings(embedding_model="custom-model")
        with closing(LMStudioEmbeddingProvider(settings, transport=httpx2.MockTransport(respond))) as provider:
            self.assertEqual(tuple(provider.embed_documents(())), ())
            self.assertEqual(inputs, [])
            provider.embed_documents(("one document",))
            provider.embed_query("a question")

        self.assertEqual(inputs, [["one document"], ["a question"]])

    def test_rejects_invalid_embedding_responses(self):
        responses = {
            "non-JSON": b"not-json",
            "missing vector": b'{"data":[]}',
            "duplicate index": b'{"data":[{"index":0,"embedding":[1,2]},{"index":0,"embedding":[3,4]}]}',
            "invalid index": b'{"data":[{"index":0,"embedding":[1,2]},{"index":2,"embedding":[3,4]}]}',
            "empty vector": b'{"data":[{"index":0,"embedding":[]},{"index":1,"embedding":[3,4]}]}',
            "zero vector": b'{"data":[{"index":0,"embedding":[0,0]},{"index":1,"embedding":[3,4]}]}',
            "inconsistent dimensions": b'{"data":[{"index":0,"embedding":[1,2]},{"index":1,"embedding":[3]}]}',
            "NaN": b'{"data":[{"index":0,"embedding":[NaN,2]},{"index":1,"embedding":[3,4]}]}',
            "non-numeric": b'{"data":[{"index":0,"embedding":["1",2]},{"index":1,"embedding":[3,4]}]}',
        }
        for case, body in responses.items():
            with self.subTest(case=case):
                transport = httpx2.MockTransport(lambda request: httpx2.Response(200, content=body))
                with closing(LMStudioEmbeddingProvider(embedding_settings(), transport=transport)) as provider:
                    with self.assertRaises(EmbeddingError):
                        provider.embed_documents(("one", "two"))

    def test_rejects_dimension_changes_across_batches(self):
        batches = iter(([1.0, 2.0], [1.0]))

        def respond(request):
            self.assertEqual(len(json.loads(request.content)["input"]), 1)
            return httpx2.Response(200, json={"data": [{"index": 0, "embedding": next(batches)}]})

        settings = embedding_settings(embedding_batch_size=1)
        with closing(LMStudioEmbeddingProvider(settings, transport=httpx2.MockTransport(respond))) as provider:
            with self.assertRaisesRegex(EmbeddingError, r"(?i)dimension"):
                provider.embed_documents(("one", "two"))

    def test_remaps_http_status_and_connection_errors(self):
        def unavailable(request):
            raise httpx2.ConnectError("connection refused", request=request)

        responses = (
            (lambda request: httpx2.Response(404, json={"error": {"message": "embedding model unavailable"}}), r"404"),
            (unavailable, r"(?i)connect"),
        )
        for respond, message in responses:
            with self.subTest(message=message):
                transport = httpx2.MockTransport(respond)
                with closing(LMStudioEmbeddingProvider(embedding_settings(), transport=transport)) as provider:
                    with self.assertRaisesRegex(EmbeddingError, message):
                        provider.embed_query("question")


class SemanticRetrieverTests(unittest.TestCase):
    def test_ranks_with_cosine_similarity_instead_of_vector_magnitude(self):
        aligned = make_chunk("aligned")
        angled = make_chunk("angled")
        provider: EmbeddingProvider = RecordingProvider(((30.0, 40.0), (0.25, 0.0)), query=(12.0, 0.0))
        retriever: Retriever = SemanticRetriever((angled, aligned), provider)

        result = retriever.search("related concept", top_k=2)

        self.assertIsInstance(result, SemanticSearchResults)
        self.assertIs(result.hits[0].chunk, aligned)
        self.assertIs(result.hits[1].chunk, angled)
        self.assertAlmostEqual(result.hits[0].score, 1.0)
        self.assertAlmostEqual(result.hits[1].score, 0.6)
        self.assertEqual(result.searched_chunks, 2)
        for duration in (result.query_embedding_ms, result.similarity_ms, result.query_ms):
            self.assertTrue(math.isfinite(duration))
            self.assertGreaterEqual(duration, 0)
        self.assertGreaterEqual(result.query_ms, result.query_embedding_ms)
        self.assertGreaterEqual(result.query_ms, result.similarity_ms)

    def test_filters_before_top_k_and_reuses_document_embeddings_between_queries(self):
        ai = make_chunk("ai", profiles=("ai", "hybrid"))
        mobile = make_chunk("mobile")
        shared = make_chunk("shared", profiles=("ai", "hybrid", "mobile"))
        provider = RecordingProvider(((1.0, 0.0), (0.8, 0.6), (0.6, 0.8)))
        chunks = (ai, mobile, shared)
        retriever = SemanticRetriever(chunks, provider)

        for profile, expected, searched in (("mobile", mobile, 2), ("ai", ai, 2), ("hybrid", ai, 3)):
            with self.subTest(profile=profile):
                result = retriever.search(f"topic for {profile}", profile=profile, top_k=1)
                self.assertEqual(result.searched_chunks, searched)
                self.assertEqual(tuple(hit.chunk for hit in result.hits), (expected,))

        self.assertEqual(len(provider.document_batches), 1)
        embedded_texts = provider.document_batches[0]
        self.assertEqual(len(embedded_texts), len(chunks))
        for text, chunk in zip(embedded_texts, chunks, strict=True):
            self.assertIn(chunk.title, text)
            self.assertIn(chunk.section, text)
            self.assertIn(chunk.content, text)
        self.assertEqual(provider.queries, ["topic for mobile", "topic for ai", "topic for hybrid"])

    def test_tied_cosine_scores_use_path_and_id_and_respect_top_k(self):
        chunks = tuple(
            make_chunk(chunk_id, path=f"technical/mobile/{stem}.md")
            for stem, chunk_id in (("c", "4"), ("b", "3"), ("a", "2"), ("a", "1"), ("a", "0"), ("c", "5"))
        )
        retriever = SemanticRetriever(chunks, RecordingProvider(((1.0, 0.0),) * len(chunks)))
        ordered = tuple(sorted(chunks, key=lambda chunk: (chunk.path, chunk.id)))

        self.assertEqual(tuple(hit.chunk for hit in retriever.search("topic").hits), ordered[:5])
        self.assertEqual(tuple(hit.chunk for hit in retriever.search("topic", top_k=2).hits), ordered[:2])
        with self.assertRaises(ValueError):
            retriever.search("topic", top_k=0)

    def test_empty_query_empty_corpus_and_disallowed_profile_skip_query_embeddings(self):
        provider = RecordingProvider(((1.0, 0.0),))
        retriever = SemanticRetriever((make_chunk("mobile"),), provider)
        empty_query = retriever.search(" \t ")
        self.assertEqual(empty_query.hits, ())
        self.assertEqual(empty_query.searched_chunks, 1)
        excluded = retriever.search("searchable", profile="ai")
        self.assertEqual(excluded.hits, ())
        self.assertEqual(excluded.searched_chunks, 0)
        self.assertEqual(provider.queries, [])

        empty_provider = RecordingProvider(())
        blank = replace(make_chunk("blank"), title="", section="", content="   ")
        for chunks in ((), (blank,)):
            empty = SemanticRetriever(chunks, empty_provider).search("searchable")
            self.assertEqual(empty.hits, ())
            self.assertEqual(empty.searched_chunks, 0)
        self.assertEqual(empty_provider.document_batches, [])
        self.assertEqual(empty_provider.queries, [])

    def test_rejects_document_vectors_with_wrong_count_dimension_or_values(self):
        chunks = (make_chunk("one"), make_chunk("two"))
        for vectors in (
            ((1.0, 0.0),),
            ((1.0, 0.0), (1.0,)),
            ((1.0, 0.0), (math.inf, 1.0)),
            ((1.0, 0.0), (0.0, 0.0)),
        ):
            with self.subTest(vectors=vectors):
                with self.assertRaises(EmbeddingError):
                    SemanticRetriever(chunks, RecordingProvider(vectors)).search("topic")

    def test_rejects_query_vectors_with_wrong_dimension_or_invalid_values(self):
        chunks = (make_chunk("one"),)
        for vector in ((1.0,), (math.nan, 0.0), (0.0, 0.0)):
            with self.subTest(vector=vector):
                retriever = SemanticRetriever(chunks, RecordingProvider(((1.0, 0.0),), query=vector))
                with self.assertRaises(EmbeddingError):
                    retriever.search("topic")


class SemanticSearchCLITests(unittest.TestCase):
    def test_cli_selects_semantic_search_and_displays_all_timing_fields(self):
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        knowledge = workspace / "knowledge"
        shutil.copytree(KNOWLEDGE_FIXTURES, knowledge)
        shutil.copytree(PROJECT_PROFILES, knowledge / "profiles")
        chunks = ingest_knowledge(knowledge, profile="mobile").chunks
        vectors = tuple((1.0, 0.0) if "subscription.cancel();" in chunk.content else (0.0, 1.0) for chunk in chunks)
        provider = RecordingProvider(vectors)
        output = io.StringIO()
        argv = [
            "interview-copilot", "rag", "search", "stop updates", "--strategy", "semantic", "--profile", "mobile", "--top-k", "1",
        ]

        with (
            chdir(workspace),
            patch.dict(os.environ, {"IC_RAG_INDEX_PATH": str(workspace / "index.sqlite3")}),
            patch.object(sys, "argv", argv),
            patch("interview_copilot.rag.embeddings.LMStudioEmbeddingProvider", return_value=provider),
            redirect_stdout(output),
        ):
            with self.assertRaises(SystemExit) as stopped:
                main()

        self.assertEqual(stopped.exception.code, 0)
        report = output.getvalue()
        self.assertIn("Profile: mobile", report)
        self.assertIn(f"Chunks searched: {len(chunks)}", report)
        for label in ("Index build", "Query embedding", "Similarity", "Search latency"):
            self.assertRegex(report, rf"{label}:\s+\d+(?:\.\d+)?\s+ms")
        self.assertIn("Source: fixture://mobile/lifecycle", report)
        self.assertIn("subscription.cancel();", report)
        self.assertEqual(provider.queries, ["stop updates"])
        self.assertTrue(provider.closed)
