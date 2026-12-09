import io
import math
import shutil
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from interview_copilot.main import main
from interview_copilot.rag.ingestion import Chunk, ingest_knowledge
from interview_copilot.rag.retrieval import BM25Retriever, DEFAULT_TOP_K, Retriever, tokenize


TESTS_DIR = Path(__file__).resolve().parent
KNOWLEDGE_FIXTURES = TESTS_DIR / "fixtures" / "rag" / "knowledge"
PROJECT_PROFILES = TESTS_DIR.parent / "knowledge" / "profiles"


def make_chunk(chunk_id, content, *, path=None, title="", section="", category="shared", profiles=("ai", "hybrid", "mobile")):
    return Chunk(
        path=path or f"{category}/{chunk_id}.md",
        title=title,
        category=category,
        source=f"fixture://{chunk_id}",
        version="1.0",
        profiles=profiles,
        id=chunk_id,
        content=content,
        section=section,
    )


class BM25RetrieverTests(unittest.TestCase):
    def test_bm25_relevance_and_scores_follow_term_frequency_and_document_length(self):
        repeated = make_chunk("repeated", "flutter flutter kotlin")
        single = make_chunk("single", "flutter dart")
        unrelated = make_chunk("unrelated", "python")
        retriever: Retriever = BM25Retriever(iter((single, unrelated, repeated)))

        result = retriever.search("Flutter")
        self.assertEqual(result.searched_chunks, 3)
        self.assertEqual(tuple(hit.chunk for hit in result.hits), (repeated, single))

        # Two of three documents contain the term, and the average length is two tokens.
        idf = math.log1p((3 - 2 + 0.5) / (2 + 0.5))
        expected_repeated = idf * 2 * (1.5 + 1) / (2 + 1.5 * (1 - 0.75 + 0.75 * 3 / 2))
        self.assertAlmostEqual(result.hits[0].score, expected_repeated)
        self.assertAlmostEqual(result.hits[1].score, idf)

    def test_technical_terms_keep_their_full_tokens_and_match_split_spellings(self):
        terms = tokenize("MethodChannel: invokeMethod, EventTransformer, bloc_concurrency, asyncio")
        self.assertEqual(terms, ("methodchannel", "invokemethod", "eventtransformer", "bloc_concurrency", "asyncio"))
        self.assertEqual(tokenize("__init__ _private foo__bar ___"), ("__init__", "_private", "foo__bar"))

        platform = make_chunk("platform", "A MethodChannel lets Dart call invokeMethod on the native side.")
        events = make_chunk("events", "An EventTransformer from bloc_concurrency controls BLoC event handling.")
        python = make_chunk("python", "An asyncio event loop schedules Python tasks.")
        retriever = BM25Retriever((platform, python, events))
        for query, expected in (
            ("MethodChannel invokeMethod", platform),
            ("method channel", platform),
            ("EventTransformer bloc_concurrency", events),
            ("event transformer bloc concurrency", events),
            ("asyncio", python),
        ):
            with self.subTest(query=query):
                self.assertEqual(retriever.search(query, top_k=1).hits[0].chunk, expected)

    def test_title_and_section_are_searchable_with_original_metadata(self):
        example = make_chunk(
            "example", "Return a structured response.", title="Platform Channels", section="Android > Error mapping",
            category="mobile", profiles=("hybrid", "mobile"),
        )
        other = make_chunk("other", "Return a structured response.")
        retriever = BM25Retriever((other, example))
        for query in ("Platform Channels", "Error mapping"):
            with self.subTest(query=query):
                result = retriever.search(query)
                self.assertEqual(len(result.hits), 1)
                self.assertIs(result.hits[0].chunk, example)
                self.assertGreater(result.hits[0].score, 0)

    def test_profile_filter_controls_scoring_corpus_and_hit_eligibility(self):
        chunks = (
            make_chunk("mobile", "retrieval lifecycle retrieval", category="mobile", profiles=("hybrid", "mobile")),
            make_chunk("ai", "retrieval vector embeddings vector", category="ai", profiles=("ai", "hybrid")),
            make_chunk("shared", "retrieval search lexical ranking index production quality"),
            make_chunk("professional", "interview notes", category="professional"),
        )
        retriever = BM25Retriever(chunks)
        query = "retrieval lifecycle vector"
        for profile in ("mobile", "ai", "hybrid"):
            with self.subTest(profile=profile):
                allowed = tuple(chunk for chunk in chunks if profile in chunk.profiles)
                filtered = retriever.search(query, profile=profile)
                isolated = BM25Retriever(allowed).search(query)
                self.assertEqual(filtered.searched_chunks, len(allowed))
                self.assertEqual(filtered.hits, isolated.hits)
                self.assertTrue(all(profile in hit.chunk.profiles for hit in filtered.hits))

    def test_tied_scores_use_path_then_id_and_respect_default_and_explicit_limits(self):
        chunks = tuple(
            make_chunk(chunk_id, "git", path=f"shared/{stem}.md")
            for stem, chunk_id in (("z", "6"), ("b", "5"), ("b", "4"), ("a", "3"), ("a", "2"), ("a", "1"), ("a", "0"))
        )
        ordered = tuple(sorted(chunks, key=lambda chunk: (chunk.path, chunk.id)))
        retriever = BM25Retriever(chunks)

        self.assertEqual(DEFAULT_TOP_K, 5)
        self.assertEqual(tuple(hit.chunk for hit in retriever.search("git").hits), ordered[:5])
        self.assertEqual(tuple(hit.chunk for hit in retriever.search("git", top_k=2).hits), ordered[:2])
        self.assertEqual(retriever.search("git", top_k=10), BM25Retriever(reversed(chunks)).search("git", top_k=10))

    def test_empty_or_unmatched_queries_return_no_hits(self):
        retriever = BM25Retriever((make_chunk("git", "git merge"),))
        for query in ("", " \t ", "...?!", "Dart"):
            with self.subTest(query=query):
                result = retriever.search(query)
                self.assertEqual(result.hits, ())
                self.assertEqual(result.searched_chunks, 1)
        empty_result = BM25Retriever(()).search("git")
        self.assertEqual(empty_result.hits, ())
        self.assertEqual(empty_result.searched_chunks, 0)
        self.assertEqual(BM25Retriever((make_chunk("empty", ""),)).search("git").hits, ())

    def test_top_k_requires_a_positive_integer(self):
        retriever = BM25Retriever((make_chunk("git", "git merge"),))
        for top_k in (0, -1, 1.5, True):
            with self.subTest(top_k=top_k):
                with self.assertRaises(ValueError):
                    retriever.search("git", top_k=top_k)


class SearchCLITests(unittest.TestCase):
    def test_cli_prints_ranked_content_metadata_profile_and_search_metrics(self):
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        knowledge = workspace / "knowledge"
        shutil.copytree(KNOWLEDGE_FIXTURES, knowledge)
        shutil.copytree(PROJECT_PROFILES, knowledge / "profiles")
        searched_chunks = len(ingest_knowledge(knowledge, profile="mobile").chunks)
        output = io.StringIO()
        argv = ["interview-copilot", "rag", "search", "cancel subscription", "--profile", "mobile", "--top-k", "1"]

        with chdir(workspace), patch.object(sys, "argv", argv), redirect_stdout(output):
            with self.assertRaises(SystemExit) as stopped:
                main()

        self.assertEqual(stopped.exception.code, 0)
        report = output.getvalue()
        self.assertIn("Profile: mobile", report)
        self.assertIn(f"Chunks searched: {searched_chunks}", report)
        self.assertRegex(report, r"Search latency:\s+\d+(?:\.\d+)?\s+ms")
        self.assertRegex(report, r"1\.\s+Score:\s+\d+(?:\.\d+)?")
        self.assertNotIn("2. Score:", report)
        self.assertIn("Title: Mobile state ownership", report)
        self.assertIn("Section: Flutter lifecycle > Disposal", report)
        self.assertIn("Category: mobile", report)
        self.assertIn("Source: fixture://mobile/lifecycle", report)
        self.assertIn("subscription.cancel();", report)
