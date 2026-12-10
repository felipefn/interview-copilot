import io
import json
import tempfile
import unittest
from collections import Counter
from contextlib import chdir, redirect_stderr, redirect_stdout
from dataclasses import replace
from math import log2
from pathlib import Path
from unittest.mock import patch

from interview_copilot.llm.benchmark import QUESTIONS, TECHNICAL_QUESTIONS
from interview_copilot.rag.cli import run_rag
from interview_copilot.rag.evaluation import (
    DEFAULT_DATASET,
    GoldenQuestion,
    RankingMetrics,
    SectionJudgment,
    evaluate_retrievers,
    load_golden_dataset,
    score_ranking,
    validate_references,
)
from interview_copilot.rag.ingestion import Chunk, ingest_knowledge
from interview_copilot.rag.retrieval import SearchHit, SearchResults

ROOT = Path(__file__).resolve().parents[1]
RANKED_A = ("a.md", "A > First")
RANKED_B = ("b.md", "B > Second")
UNLABELED = ("b.md", "B > Other")


class FixtureRetriever:
    def __init__(self, chunks):
        self.chunks = chunks
        self.calls = []

    def search(self, query, *, profile, top_k):
        self.calls.append((query, profile, top_k))
        return SearchResults(tuple(SearchHit(chunk, 0.9) for chunk in self.chunks[:top_k]), len(self.chunks))


def question_fixture(question_id="mobile-fixture", **changes):
    question = GoldenQuestion(
        question_id, "mobile", "dev", "Which passage is primary?", "medium", "conceptual",
        (SectionJudgment(*RANKED_A, 1), SectionJudgment(*RANKED_B, 2)), False,
    )
    return replace(question, **changes)


def chunk_fixture(key=RANKED_A, chunk_id="first"):
    path, section = key
    return Chunk(path, "Fixture", "mobile", "fixture", None, ("mobile",), chunk_id, "Fixture text", section)


class RankingMetricTests(unittest.TestCase):
    def test_multiple_documents_grades_and_original_duplicate_positions(self):
        labels = {RANKED_A: 1, RANKED_B: 2}
        ranking = (UNLABELED, RANKED_A, RANKED_A, RANKED_B)
        ideal = 3 + 1 / log2(3)

        one = score_ranking(ranking, labels, 1)
        self.assertEqual(one, RankingMetrics(0, 0, 0, 0, 0))
        three = score_ranking(ranking, labels, 3)
        self.assertEqual((three.hit_rate, three.precision, three.recall, three.mrr), (1, 1 / 3, 0.5, 0.5))
        self.assertAlmostEqual(three.ndcg, 1 / log2(3) / ideal)
        four = score_ranking(ranking, labels, 4)
        self.assertEqual((four.hit_rate, four.precision, four.recall, four.mrr), (1, 0.5, 1, 0.5))
        self.assertAlmostEqual(four.ndcg, (1 / log2(3) + 3 / log2(5)) / ideal)

    def test_empty_and_short_rankings_and_ideal_order(self):
        labels = {RANKED_A: 1, RANKED_B: 2}
        self.assertEqual(score_ranking((), labels, 5), RankingMetrics(0, 0, 0, 0, 0))
        self.assertEqual(score_ranking((RANKED_B,), labels, 1), RankingMetrics(1, 1, 0.5, 1, 1))
        self.assertEqual(score_ranking((RANKED_B, RANKED_A), labels, 5), RankingMetrics(1, 0.4, 1, 1, 1))


class EvaluationTests(unittest.TestCase):
    def test_filters_profile_and_split_and_uses_one_ranking_per_strategy(self):
        questions = (
            question_fixture(),
            question_fixture("ai-fixture", profile="ai"),
            question_fixture("holdout", split="final"),
        )
        lexical = FixtureRetriever((chunk_fixture(), chunk_fixture(RANKED_B, "second")))
        empty = FixtureRetriever(())
        report = evaluate_retrievers(questions, {"bm25": lexical, "semantic": empty},
                                     profile="mobile", split="dev", top_ks=(2, 1, 2))
        self.assertEqual(lexical.calls, [(questions[0].question, "mobile", 2)])
        self.assertEqual(empty.calls, lexical.calls)
        self.assertEqual(report["bm25"].metrics_at_k[1].recall, 0.5)
        self.assertEqual(report["bm25"].metrics_at_k[2].recall, 1)
        self.assertEqual(report["semantic"].metrics_at_k[2].recall, 0)
        self.assertEqual(report["semantic"].worst(2)[0].question.id, questions[0].id)
        held_out = evaluate_retrievers(questions, {"bm25": lexical}, profile="mobile", split="final", top_ks=(1,))
        self.assertEqual(held_out["bm25"].questions[0].question.id, "holdout")

    def test_uncovered_questions_are_reported_separately_and_enter_latency_only(self):
        covered = question_fixture()
        uncovered = question_fixture("uncovered", expected=(), unanswerable=True, query_type="out_of_scope")
        retriever = FixtureRetriever((chunk_fixture(), chunk_fixture(chunk_id="same-section")))
        with patch("interview_copilot.rag.evaluation.perf_counter", side_effect=(0, 0.010, 1, 1.030)):
            report = evaluate_retrievers((covered, uncovered), {"bm25": retriever},
                                         profile="mobile", split="dev", top_ks=(2,))["bm25"]
        self.assertEqual(report.covered_questions, 1)
        self.assertEqual(report.uncovered_questions, 1)
        self.assertEqual(report.uncovered_with_results, 1)
        self.assertEqual(report.metrics_at_k[2].hit_rate, 1)
        self.assertEqual(report.metrics_at_k[2].precision, 0.5)
        self.assertAlmostEqual(report.latency.mean_ms, 20)
        self.assertAlmostEqual(report.latency.p50_ms, 20)
        self.assertAlmostEqual(report.latency.p95_ms, 29)
        self.assertEqual(tuple(hit.relevance for hit in report.questions[0].ranking), (1, 0))
        self.assertEqual(report.questions[1].metrics_at_k, {})
        self.assertIsNone(report.questions[1].ranking[0].relevance)
        self.assertEqual(tuple(result.question.id for result in report.worst(2)), (covered.id,))
        only_uncovered = evaluate_retrievers((uncovered,), {"bm25": FixtureRetriever(())},
                                             profile="mobile", split="dev", top_ks=(2,))["bm25"]
        self.assertIsNone(only_uncovered.metrics_at_k[2])
        self.assertEqual(only_uncovered.uncovered_with_results, 0)


class GoldenDatasetTests(unittest.TestCase):
    def test_gold_records_cover_profiles_splits_and_existing_sections(self):
        questions = load_golden_dataset(ROOT / DEFAULT_DATASET)
        corpus = ingest_knowledge(ROOT / "knowledge")
        self.assertEqual(Counter(question.profile for question in questions), {"mobile": 15, "ai": 15, "hybrid": 15})
        for profile in ("mobile", "ai", "hybrid"):
            subset = tuple(question for question in questions if question.profile == profile)
            self.assertEqual(Counter(question.split for question in subset), {"dev": 10, "final": 5})
            self.assertEqual(sum(question.unanswerable for question in subset), 2)
            self.assertEqual(len({question.query_type for question in subset}), 6)
            validate_references(subset, corpus.chunks)
        self.assertEqual(len({question.question for question in questions}), 45)
        self.assertFalse({question.question for question in questions}.intersection((*QUESTIONS, *TECHNICAL_QUESTIONS)))

    def test_validation_rejects_missing_sections_and_cross_profile_labels(self):
        chunk = chunk_fixture()
        labeled = question_fixture(expected=(SectionJudgment(*RANKED_A, 2),))
        validate_references((labeled,), (chunk,))
        for invalid in (replace(labeled, profile="ai"), replace(labeled, expected=(SectionJudgment(*RANKED_B, 2),))):
            with self.subTest(question=invalid), self.assertRaisesRegex(ValueError, "absent or unavailable"):
                validate_references((invalid,), (chunk,))

    def test_loader_reports_invalid_labels_with_line_number(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "invalid.jsonl"
        row = json.loads((ROOT / DEFAULT_DATASET).read_text(encoding="utf-8").splitlines()[0])
        for invalid, message in (
            ([row, row], "duplicate question ID"),
            ([row | {"unanswerable": True}], "nonempty list"),
            ([row | {"expected": [row["expected"][0] | {"relevance": True}]}], "relevance"),
        ):
            with self.subTest(message=message):
                path.write_text("\n".join(map(json.dumps, invalid)), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, rf"invalid.jsonl:\d+:.*{message}"):
                    load_golden_dataset(path)


class EvaluationCLITests(unittest.TestCase):
    def test_lexical_cli_can_export_multiple_cutoffs_and_only_final_rows(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        output = folder / "report.json"
        terminal = io.StringIO()
        with chdir(ROOT), redirect_stdout(terminal), patch(
            "interview_copilot.rag.embeddings.LMStudioEmbeddingProvider",
            side_effect=AssertionError("BM25 does not need an embedding provider"),
        ):
            self.assertEqual(run_rag([
                "evaluate", "--profile", "mobile", "--strategy", "bm25", "--split", "final",
                "--top-k", "5", "1", "--top-k", "3", "--output", str(output),
            ]), 0)
        result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["top_k"], [1, 3, 5])
        self.assertEqual(list(result["strategies"]), ["bm25"])
        bm25 = result["strategies"]["bm25"]
        self.assertEqual((bm25["covered_questions"], bm25["uncovered_questions"]), (4, 1))
        self.assertEqual({row["question"]["split"] for row in bm25["questions"]}, {"final"})
        self.assertEqual(set(bm25["metrics_at_k"]), {"1", "3", "5"})
        self.assertIn("Worst covered questions at K=5", terminal.getvalue())

    def test_cli_rejects_invalid_cutoffs(self):
        with chdir(ROOT), redirect_stderr(io.StringIO()) as terminal:
            with self.assertRaises(SystemExit) as stopped:
                run_rag(["evaluate", "--profile", "mobile", "--top-k", "-1"])
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("top-k values must be positive integers", terminal.getvalue())


if __name__ == "__main__":
    unittest.main()
