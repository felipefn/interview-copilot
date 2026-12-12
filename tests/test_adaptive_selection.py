import unittest
from pathlib import Path

from interview_copilot.adaptive_question import AnswerStyle, understand_question
from interview_copilot.config import Settings
from interview_copilot.rag.adaptive_selection import QueryRank, select_adaptive_evidence
from interview_copilot.rag.context import build_context
from interview_copilot.rag.hybrid import HybridHit, RankingEntry
from interview_copilot.rag.ingestion import Chunk
from interview_copilot.rag.inspection import GenerationInspection
from interview_copilot.rag.live_answer import LiveAnswerSession
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.professional import load_candidate
from interview_copilot.rag.retrieval import SearchHit
from interview_copilot.rag.search import RetrievalResult
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]


def evidence(key, body, *, title="An implementation guide", section="Detailed notes", score=1):
    return SearchHit(Chunk(f"{key}.md", title, "shared", "Fictional test source",
                           "1", ("mobile",), key, body, section), score)


def choose(question, *hits, top_k=5, rankings=None):
    return select_adaptive_evidence(hits, understand_question(question), top_k=top_k, rankings=rankings)


class AdaptiveSelectionTests(unittest.TestCase):
    def test_exact_identifiers_in_body_with_complementary_example_and_duplicate(self):
        comparison = evidence("compare", "A BatchWriter buffers items. A DirectWriter writes one at a time.")
        example = evidence("example", "The operation can be awaited.\n\n```python\nawait BatchWriter().flush()\n```")
        duplicate = evidence("duplicate", comparison.chunk.content)
        near_name = evidence("near-name", "A FakeBatchWriter exposes metrics.", title="BatchWriter and DirectWriter")
        selected = choose("How do BatchWriter and DirectWriter differ?", near_name, example, comparison, duplicate)
        self.assertEqual(selected.hits, (comparison, example))
        self.assertEqual(selected.reasons["near-name"], "insufficient_question_support")
        self.assertEqual(selected.reasons["duplicate"], "duplicate_text")

    def test_dotted_identifier_requires_full_spelling(self):
        unrelated = evidence("unrelated", "Network traffic is paced by a token.")
        exact = evidence("exact", "Use traffic.shape to keep the burst within its interval.")
        self.assertEqual(choose("What does traffic.shape do?", unrelated, exact).hits, (exact,))

    def test_semantic_corroboration_uses_ordinals_and_requires_body(self):
        question = "Which retry deadline applies?"
        strong_but_unrelated = evidence("unrelated", "Queue depth is bounded.", score=99999)
        plausible = evidence("same", "Save the retry state.", section="Deadline", score=-0.5)
        ranks = {hit.chunk.id: (QueryRank("semantic", 1), QueryRank("semantic", 2))
                 for hit in (strong_but_unrelated, plausible)}
        self.assertEqual(choose(question, strong_but_unrelated, plausible).hits, ())
        self.assertEqual(choose(question, strong_but_unrelated, plausible, rankings=ranks).hits, (plausible,))
        hybrid = HybridHit(plausible.chunk, -99, RankingEntry(8, 707), RankingEntry(2, 0.3))
        self.assertEqual(choose(question, strong_but_unrelated, hybrid).hits, (hybrid,))
        self.assertEqual(choose("What is Blorvax?", hybrid, rankings=ranks).hits, ())

    def test_compound_reserves_slots_for_both_supported_intents(self):
        first = evidence("first", "Retry requests with an idempotency key before recording the payment outcome.")
        rephrased = evidence("duplicate", first.chunk.content)
        second = evidence("second", "A heap snapshot exposes retained objects and their ownership paths.")
        selected = choose("How do you retry requests with an idempotency key? How do you inspect a heap snapshot?",
                          first, rephrased, second, top_k=2)
        self.assertEqual(selected.hits, (first, second))
        self.assertEqual(selected.matches["first"], (0,))
        self.assertEqual(selected.matches["second"], (1,))

    def test_fundamental_definition_can_include_one_focused_intro(self):
        adjacent = evidence("adjacent", "A mutex guards an object in another module.", title="Locking in practice")
        overview = evidence("overview", "A mutex grants exclusive access to shared state.", title="Mutex Fundamentals")
        selected = choose("What is a mutex, and why is it used?", adjacent, overview)
        self.assertEqual(selected.hits, (overview,))
        self.assertEqual(selected.reasons["adjacent"], "related_definition_covered")

    def test_empty_compound_can_use_distinct_body_anchors_in_one_sentence(self):
        question = "Which worker holds leases? How do you identify the callback that keeps them live?"
        adjacent = evidence("adjacent", "Leases expire after an interval. A callback reports cache health.")
        incidental = evidence("incidental", "Use a callback to export charts.")
        focused = evidence("focused", "Trace leases to a callback before releasing a slot.")
        selected = choose(question, adjacent, incidental, focused)
        self.assertEqual(selected.hits, (focused,))
        self.assertEqual(selected.matches["focused"], (0, 1))
        self.assertEqual(selected.reasons["focused"], "selected_for_local_cross_intent_support")
        self.assertEqual(choose(question, adjacent, incidental).hits, ())
        self.assertEqual(choose(question, adjacent, incidental, adjacent, focused).hits, ())

    def test_top_section_can_rescue_a_sparse_compound_without_claiming_heading_only_coverage(self):
        question = ("In a split tunnel, which outage notifications go to each tunnel "
                    "and which initialization belongs to the whole router?")
        focused = evidence("focused", "The router loads its tables once at startup.",
                           title="Outage coordination", section="Outage coordination > Router startup")
        heading_only = evidence("heading-only", "Policies are read from a disk.",
                                title="Outage coordination", section="Outage coordination > Router startup")
        disjoint = evidence("disjoint", "The router loads its tables once at startup.", section="Router startup")
        selected = choose(question, focused, disjoint)
        self.assertEqual(selected.hits, (focused,))
        self.assertEqual(selected.matches["focused"], (2,))
        self.assertEqual(selected.reasons["focused"], "selected_for_section_and_heading_support")
        self.assertEqual(choose(question, heading_only, focused).hits, ())
        self.assertEqual(choose("Which initialization is required for the router?", focused).hits, ())
        self.assertEqual(choose(question, focused, top_k=0).hits, ())

    def test_truncation_does_not_remove_contiguous_qualifier(self):
        first = "Call await with a deadline."
        qualified = f"{first}\n\nHowever, a timeout does not stop work. " + "Keep ownership explicit. " * 22
        hit = evidence("evidence", qualified)
        prefix = evidence("evidence", first)
        prefix_budget = build_context((prefix,)).tokens
        self.assertEqual(build_context((hit,), budget=prefix_budget).entries[0].text, first)
        protected = build_context((hit,), budget=prefix_budget, preserve_qualifiers=True)
        self.assertEqual(protected.entries, ())
        full = build_context((hit,), preserve_qualifiers=True)
        self.assertEqual(full.entries[0].text, qualified)
        self.assertLessEqual(full.tokens, full.budget)


class AdaptiveLivePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = load_profiles(ROOT / "knowledge")["mobile"]
        cls.candidate = load_candidate(ROOT / "evaluation/technical-regression/candidate-fixture.toml")
        cls.settings = Settings("http://127.0.0.1:1234/v1", "fixture", "secret", 0, 384, 5, 120, 0, False)
        cls.runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "fixture")

    def prepare(self, question, style, retrieval):
        session = LiveAnswerSession(self.settings, self.profile, self.runtime, retrieval,
                                    candidate=self.candidate, style=style)
        inspector = GenerationInspection("fixture", "test", "test", {}, "mobile", style, "secret")
        result = session.prepare((TranscriptionEvent("final", "one", question, 100),), inspector=inspector)
        return result, inspector.retrieval

    def test_experience_only_skips_technical_search_across_all_styles(self):
        def no_search(_):
            self.fail("Experience-only question searched technical evidence")

        for style in AnswerStyle:
            with self.subTest(style=style):
                _, report = self.prepare("Tell me about a time you led a production rollback.",
                                         style, no_search)
                self.assertEqual(report["decision"]["search_reason"], "experience_only")
                self.assertFalse(report["decision"]["searched"])
                self.assertGreater(report["professional_context_tokens"], 0)

    def test_checked_context_and_intent_coverage_are_recorded(self):
        passage = evidence("mutex", "A mutex gives exclusive access to shared state.", title="Mutex Fundamentals")
        for style in AnswerStyle:
            with self.subTest(style=style):
                _, report = self.prepare("What is a mutex?", style, lambda _: RetrievalResult("bm25", (passage,)))
                self.assertTrue(report["decision"]["searched"])
                self.assertTrue(report["decision"]["used"])
                self.assertGreater(report["technical_context_tokens"], 0)
                support = report["intent_coverage"][0]["included_support"]
                self.assertEqual(support, [{"chunk_id": "mutex", "matched_terms": ["mutex"]}])

    def test_resume_verb_preserves_technical_compound_intents(self):
        passage = evidence("stream", "Use a reconnect cursor to resume a WebSocket stream after a disconnect.",
                           title="WebSocket lifecycle")
        question = "After a disconnect, how should it resume the stream, and which measurements separate slow startup?"
        _, report = self.prepare(question, AnswerStyle.NATURAL, lambda _: RetrievalResult("bm25", (passage,)))
        self.assertTrue(report["decision"]["searched"])
        self.assertTrue(report["decision"]["used"])
        self.assertEqual(report["intent_coverage"][0]["kind"], "explanation")
