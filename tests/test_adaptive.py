import unittest
from pathlib import Path

from interview_copilot.adaptive_question import AnswerStyle, understand_question
from interview_copilot.question_detection import QuestionDetector, contextual_manual_question
from interview_copilot.question_understanding import TechnicalVocabulary
from interview_copilot.rag.adaptive import select_evidence, technical_queries
from interview_copilot.rag.retrieval import BM25Retriever
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.search import ingest_technical_knowledge
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]
PREFACE = "I saw on your résumé that you migrated a native Android application to Flutter."
MIGRATION = "Could you explain why you did that, how you approached the migration, and what challenges you faced?"


class AdaptiveDetectionTests(unittest.TestCase):
    def test_enumerated_questions_survive_revisions_and_intervening_statements(self):
        detector = QuestionDetector()
        answers = []
        events = [
            ("partial", "1", "One, what is Flutter"),
            ("final", "1", "One, what is Flutter, and why is it used?"),
            ("final", "2", "Flutter draws widgets."),
            ("final", "3", "That choice still depends on the product."),
            ("partial", "4", "Two, what is"),
            ("final", "4", "Two, what is Dart, and why does Flutter use it?"),
            ("final", "4", "Two, what is Dart, and why does Flutter use it?"),
        ]
        for index, (kind, segment, text) in enumerate(events):
            answers.extend(
                d.question.original for d in detector.observe(
                    TranscriptionEvent(kind, segment, text, int(segment) * 1000), index / 2,
                ) if d.question
            )
        self.assertEqual(answers, [events[1][2], events[5][2]])
        for prefix in ("First, ", "Second, ", "Next question. ", "2. ", "Number two: "):
            with self.subTest(prefix=prefix):
                event = TranscriptionEvent("final", prefix, prefix + "what is Dart?", 18_000)
                self.assertIsNotNone(detector.observe(event, 10)[0].question)

    def test_rhetorical_and_incomplete_enumerated_turns_do_not_fire(self):
        for text in ("Does that make sense?", "Who cares?", "First, what is the", "Two people joined."):
            with self.subTest(text=text):
                detector = QuestionDetector()
                decisions = detector.observe(TranscriptionEvent("final", "1", text, 0), 0)
                final = detector.on_silence(2)
                self.assertFalse(any(d.question for d in (*decisions, final) if d))

    def test_resume_preface_and_continuation_use_one_snapshot(self):
        detector = QuestionDetector()
        segments = [
            TranscriptionEvent("final", "1", PREFACE, 0),
            TranscriptionEvent("final", "2", "Could you explain why you did that?", 800),
            TranscriptionEvent("final", "3", "And how you approached the migration?", 1500),
        ]
        for index, event in enumerate(segments):
            self.assertFalse(any(d.question for d in detector.observe(event, index / 4)))
        question = detector.on_silence(2).question
        self.assertEqual(question.segments, tuple(segments))
        self.assertEqual(question.original, "\n".join(event.text for event in segments))
        self.assertEqual(contextual_manual_question(tuple(segments[:2])).segments, tuple(segments[:2]))

    def test_explicit_coordinator_keeps_a_compound_question_open_across_segments(self):
        detector = QuestionDetector()
        first = TranscriptionEvent("final", "1", "How would you build a cache and?", 0)
        second = TranscriptionEvent("final", "2", "How would you test it?", 800)
        self.assertEqual(detector.observe(first, 0), ())
        question = detector.observe(second, 0.6)[0].question
        self.assertEqual(question.segments, (first, second))


class AdaptiveUnderstandingTests(unittest.TestCase):
    def test_personal_question_preserves_context_and_covers_three_intents(self):
        plan = understand_question(PREFACE + "\n" + MIGRATION)
        self.assertTrue(plan.personal)
        self.assertTrue(plan.related)
        self.assertIn(PREFACE, plan.question)
        self.assertEqual([intent.kind for intent in plan.intents], ["motivation", "implementation", "challenges"])
        prompt = plan.instructions(AnswerStyle.NATURAL)
        self.assertIn("Leave the premise unconfirmed", prompt)
        self.assertNotIn("Leave the premise unconfirmed", plan.instructions(AnswerStyle.NATURAL, has_professional_evidence=True))

    def test_distinguishes_independent_blocks_and_referential_follow_up(self):
        self.assertTrue(understand_question("What is Flutter? Why is it used?").related)
        plan = understand_question("What is Flutter? How would you design a replicated database?")
        self.assertFalse(plan.related)
        self.assertEqual([item.kind for item in plan.intents], ["definition", "architecture"])
        self.assertIn("own short block", plan.instructions(AnswerStyle.NATURAL))

    def test_styles_and_behavioral_intent(self):
        plan = understand_question("Tell me about a time when you resolved a conflict.")
        self.assertEqual(plan.intents[0].kind, "behavioral")
        self.assertIn("contractions", plan.instructions(AnswerStyle.NATURAL))
        self.assertIn("three to five", plan.instructions(AnswerStyle.TALKING_POINTS))
        self.assertIn("for study", plan.instructions(AnswerStyle.DETAILED))

    def test_flutter_cue_can_disambiguate_dart_without_touching_dark_mode(self):
        profile = load_profiles(ROOT / "knowledge")["mobile"]
        vocab = TechnicalVocabulary.load(ROOT / "knowledge/vocabulary", profile)
        self.assertIn("what is Dart", vocab.interpret("Two, what is dark, and why does Flutter use it?").interpreted)
        self.assertEqual(vocab.interpret("How does Flutter handle dark mode?").interpreted,
                         "How does Flutter handle dark mode?")


class AdaptiveEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.retriever = BM25Retriever(ingest_technical_knowledge(ROOT / "knowledge", profile="mobile").chunks)

    def retrieve(self, question):
        plan = understand_question(question)
        candidates = [
            result for query in technical_queries(plan, None)
            for result in self.retriever.search(query, profile="mobile", top_k=5).hits
        ]
        return select_evidence(candidates, plan, top_k=5)

    def test_basic_definitions_use_one_subject_specific_source(self):
        for topic, question in (
            ("Flutter", "What is Flutter, and why is it used?"),
            ("Dart", "What is Dart, and why does Flutter use it?"),
        ):
            with self.subTest(topic=topic):
                selected = self.retrieve(question)
                self.assertEqual([hit.chunk.title for hit in selected], [topic + " Fundamentals"])

    def test_unknown_definition_abstains_and_advanced_question_keeps_relevant_sources(self):
        self.assertEqual(self.retrieve("What is Zorblax, and why does Flutter use it?"), ())
        selected = self.retrieve("Compare sequential and restartable EventTransformer strategies for a Flutter search box.")
        self.assertTrue(any("EventTransformer" in hit.chunk.section for hit in selected))
        self.assertTrue(any("cancellation tests" in hit.chunk.section for hit in selected))
        self.assertEqual(len({(hit.chunk.path, hit.chunk.section) for hit in selected}), len(selected))
        self.assertFalse(any(hit.chunk.title == "Flutter Fundamentals" for hit in selected))
