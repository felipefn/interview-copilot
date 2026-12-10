import unittest
from pathlib import Path

from interview_copilot.adaptive_question import AnswerStyle, understand_question
from interview_copilot.config import Settings
from interview_copilot.question_detection import QuestionDetector
from interview_copilot.rag.answer_prompt import format_answer_messages
from interview_copilot.rag.live_answer import LiveAnswerSession
from interview_copilot.rag.professional import ProfessionalRecord
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.search import RetrievalResult
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]
PREFACE = "I saw that you integrated native SDKs into Flutter."
ASK = "Could you explain why you did that, how you implemented it, and what challenges you faced?"
QUESTION = f"{PREFACE} {ASK}"


class SpokenAnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = load_profiles(ROOT / "knowledge")["mobile"]

    def test_native_sdk_premise_and_three_asks_stay_together_in_auto_mode(self):
        detector = QuestionDetector()
        before = TranscriptionEvent("final", "one", PREFACE, 100)
        after = TranscriptionEvent("final", "two", ASK, 500)
        self.assertEqual(detector.observe(before, 0), ())
        self.assertEqual(detector.observe(after, 0.4), ())
        decision = detector.on_silence(1.3)
        self.assertEqual(decision.question.segments, (before, after))

    def test_hypothetical_reframes_prompt_without_editing_question_or_retrieval(self):
        queries = []

        def search(query):
            queries.append(query)
            return RetrievalResult("bm25")

        settings = Settings("http://127.0.0.1:1234/v1", "test", "token", 0.0, 384, 5, 120, 0, False)
        runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "test")
        session = LiveAnswerSession(settings, self.profile, runtime, search)
        prepared = session.prepare((TranscriptionEvent("final", "one", QUESTION, 100),))
        self.assertEqual(prepared.question, QUESTION)
        self.assertEqual(queries[0], QUESTION)
        system, user = (message["content"] for message in prepared.prompt.messages)
        self.assertIn("Hypothetical project brief", user)
        self.assertNotIn("I saw that you", user)
        self.assertIn("why you'd do it", user)
        self.assertIn("how you'd implement it", user)
        self.assertIn("what challenges you'd expect", user)
        self.assertIn("conditional throughout", system)

    def test_only_confirmed_packed_work_can_leave_reported_premise_intact(self):
        plan = understand_question(QUESTION)
        records = (
            ProfessionalRecord("real", "experience", "Flutter plugin", ("mobile",), ("Flutter",),
                               "Integrated a native SDK", (), "Example Team", "Developer", False),
            ProfessionalRecord("sample", "experience", "Sample plugin", ("mobile",), ("Flutter",),
                               "Fictional details", (), "Example Team", "Developer", True),
            ProfessionalRecord("skill", "professional_skill", "Flutter", ("mobile",), ("Flutter",),
                               "Flutter competency", (), "", "", False),
        )
        for record in records:
            with self.subTest(record=record.id):
                block = f"<professional_context>\n{record.as_evidence()}\n</professional_context>"
                system, user = format_answer_messages(QUESTION, self.profile, None, professional_block=block,
                                                      live_instructions=plan)
                if record.id == "real":
                    self.assertIn(PREFACE, user["content"])
                    self.assertNotIn("conditional throughout", system["content"])
                else:
                    self.assertIn("Hypothetical project brief", user["content"])
                    self.assertIn("conditional throughout", system["content"])

    def test_order_and_conflict_prompts_apply_only_to_natural(self):
        plan = understand_question("Can a sequential Bloc handler finish out of order?")
        self.assertIn("B can't finish before A", plan.instructions(AnswerStyle.NATURAL))
        for style in (AnswerStyle.TALKING_POINTS, AnswerStyle.DETAILED):
            self.assertNotIn("B can't finish before A", plan.instructions(style))
        conflict = understand_question("How would you implement offline synchronization, and how would you handle conflicts?")
        delivery = conflict.instructions(AnswerStyle.NATURAL)
        self.assertIn("detect the conflict", delivery)
        self.assertIn("decide which changes to keep", delivery)

    def test_behavioral_request_without_a_reported_premise_is_also_hypothetical(self):
        plan = understand_question("Tell me about a time you debugged an intermittent failure.")
        system, _ = format_answer_messages(plan.question, self.profile, None, live_instructions=plan)
        self.assertIn("conditional throughout", system["content"])
        self.assertIn("only for the specific confirmed activity", system["content"])
