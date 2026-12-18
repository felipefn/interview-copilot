"""Regressions from the Sonnet validation: context questions, "worked on", professional follow-ups."""

import asyncio
import unittest
from dataclasses import replace
from io import StringIO
from pathlib import Path

from interview_copilot.adaptive_question import understand_question
from interview_copilot.answer_presentation import InterviewType
from interview_copilot.config import Settings
from interview_copilot.conversation import ConversationContextManager
from interview_copilot.live import GenerationTrigger, LiveTerminal
from interview_copilot.live_protocol import GenerationConfiguration, JsonSessionOutput, QuestionNormalized
from interview_copilot.llm.cloud import CloudSharing
from interview_copilot.question_detection import QuestionDetector, _classify
from interview_copilot.rag.answer import AnswerRetrieval
from interview_copilot.rag.live_answer import LiveAnswerSession, professional_chain
from interview_copilot.rag.professional import CandidateProfile, ProfessionalRecord
from interview_copilot.rag.professional_grounding import ProfessionalIntent, professional_intent
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]
Q3 = ("A Flutter screen with a large dynamic list is dropping frames. "
      "How would you investigate the problem before deciding what to optimize?")
Q7 = ("Tell me about your experience as a mobile developer and the kinds of projects you have worked on.")
Q7_ASR = "Tell me about your experiences, a mobile developer and the kinds of projects you have worked on."
Q8 = "Which of those projects was the most technically challenging, and what was your contribution?"
Q8_FIRST = "Which of those projects was the most technically challenging?"
Q8_SECOND = "And what was your contribution?"
SHARE_ALL = CloudSharing(authorized=True, question=True, recent_context=True, professional_records=True)


def record(identifier, title, details):
    return ProfessionalRecord(identifier, "experience", title, ("mobile",), ("Flutter",), details, (),
                              "Fixture Org", "Mobile Developer", False)


CANDIDATE = CandidateProfile("Fixture", "Mobile developer", (
    record("bank", "Mobile Developer — client project: Bank", "Built PAYMENT_SENTINEL flows in Flutter."),
    record("tickets", "Mobile Developer — client project: Tickets", "Maintained TICKETS_SENTINEL check-in app."),
))


def detect(events, history=True):
    """Replay (seconds, event) pairs and return detected question texts with their times."""
    detector = QuestionDetector()
    detector._has_history = history
    found = []
    for now, event in events:
        if detector.deadline is not None and detector.deadline <= now:
            deadline = detector.deadline
            if (decision := detector.on_silence(deadline)) and decision.question:
                found.append((deadline, decision.question.original))
        found += [(now, d.question.original) for d in detector.observe(event, now) if d.question]
    while detector.deadline is not None:
        deadline = detector.deadline
        if (decision := detector.on_silence(deadline)) and decision.question:
            found.append((deadline, decision.question.original))
    return found


def final(segment, text, stamp=0):
    return TranscriptionEvent("final", segment, text, stamp)


class ContextQuestionTests(unittest.TestCase):
    def test_context_followed_by_question_is_one_complete_question(self):
        for text in (Q3, "A Flutter screen is dropping frames. How would you investigate it?",
                     "Our payment SDK sometimes returns late. How would you handle that?",
                     "Suppose the app is already in production. What would you change first?"):
            with self.subTest(text):
                self.assertEqual(_classify(text, has_history=False), ("contextual question", True))
                (_, original), = detect([(0.0, final("1", text))], history=False)
                self.assertEqual(original, text)

    def test_statements_containing_how_or_what_stay_statements(self):
        for text in ("We migrated the app last year. It took two months.", "I know how you did it. It was great.",
                     "The app is slow? No, it is fine.", "I asked how they would do it.",
                     "How it works is simple. We tested it."):
            with self.subTest(text):
                self.assertIsNone(_classify(text, has_history=True)[0])

    def test_preposition_after_its_verb_ends_a_complete_question(self):
        for text in (Q7, "Tell me about the projects you worked on.", "Which project did you work on?",
                     "What are you working on?"):
            with self.subTest(text):
                self.assertTrue(_classify(text, has_history=False)[1])
        for text in ("Tell me about your work on.", "Which project did you work on",
                     "Tell me about the projects you worked on and", "How would you limit the impact of?"):
            with self.subTest(text):
                self.assertFalse(_classify(text, has_history=False)[1])


class ProfessionalIntentTests(unittest.TestCase):
    def test_background_questions_survive_asr_slips(self):
        for text in (Q7, Q7_ASR, "Tell me about your experiences, a mobile developer",
                     "Tell me about the projects you have worked on.", "What were your responsibilities there?",
                     "Tell me about your career so far."):
            with self.subTest(text):
                plan = understand_question(text)
                self.assertTrue(plan.asks_about_experience)
                self.assertIn(professional_intent(plan, InterviewType.MIXED),
                              {ProfessionalIntent.BACKGROUND, ProfessionalIntent.PAST})
        self.assertIs(professional_intent(understand_question(Q7_ASR), InterviewType.TECHNICAL),
                      ProfessionalIntent.BACKGROUND)

    def test_follow_up_is_professional_only_after_a_professional_question(self):
        for question in (Q8, Q8_FIRST, "And what was your contribution?", "What did you do?",
                         "Why was it difficult?", "What happened next?", "What was the result?", "Which one?"):
            with self.subTest(question):
                self.assertEqual(professional_chain(question, Q7, InterviewType.MIXED), Q7)
                self.assertIsNone(professional_chain(question, "How does Flutter render a list?", InterviewType.MIXED))
                self.assertIsNone(professional_chain(question, None, InterviewType.MIXED))
        self.assertIsNone(professional_chain("How does an isolate work?", Q7, InterviewType.MIXED))
        self.assertIs(professional_intent(understand_question(Q8_FIRST), InterviewType.MIXED), ProfessionalIntent.TECHNICAL)
        chained = understand_question(Q8, professional_context=Q7)
        self.assertIs(professional_intent(chained, InterviewType.MIXED), ProfessionalIntent.BACKGROUND)


class SplitQuestionTests(unittest.TestCase):
    def test_asr_split_professional_follow_up_becomes_one_question(self):
        # Timings measured with SpeechAnalyzer: the next partial arrives about 0.9 s after the final.
        found = detect([(0.0, final("1", Q8_FIRST)), (0.9, TranscriptionEvent("partial", "2", "And", 3)),
                        (2.9, final("2", Q8_SECOND, 3))])
        self.assertEqual([text for _, text in found], [f"{Q8_FIRST}\n{Q8_SECOND}"])

    def test_one_segment_follow_up_and_independent_questions_are_not_delayed(self):
        self.assertEqual(detect([(0.0, final("1", Q8))]), [(0.0, Q8)])
        found = detect([(0.0, final("1", "What is a Future in Dart?")), (3.0, final("2", "How does an isolate work?", 3))])
        self.assertEqual(found, [(0.0, "What is a Future in Dart?"), (3.0, "How does an isolate work?")])

    def test_reference_without_continuation_waits_only_the_grace_window(self):
        found = detect([(0.0, final("1", Q8_FIRST)), (3.0, final("2", "Thanks.", 3))])
        self.assertEqual(found, [(1.2, Q8_FIRST)])


def session(sharing, candidate=CANDIDATE):
    runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "fixture-model")
    settings = Settings("http://127.0.0.1:1234/v1", "fixture-model", "lm-studio", 0.4, 1024, 5, 10, 4, True,
                        generation_provider="anthropic")
    return LiveAnswerSession(settings, load_profiles(ROOT / "knowledge")["mobile"], runtime,
                             lambda _: AnswerRetrieval("bm25"), candidate=candidate, sharing=sharing)


class FollowUpPromptTests(unittest.TestCase):
    def prepare(self, sharing, answer="PREVIOUS_ANSWER_SENTINEL worked on the bank project.", question=Q8):
        earlier = final("1", "Q7 RAW_TRANSCRIPT_SENTINEL " + Q7, 1)
        return session(sharing).prepare((earlier, final("2", question, 2)), recent_question=Q7, recent_answer=answer)

    def test_both_authorized_sends_previous_turn_and_the_chain_records(self):
        prompt = repr(self.prepare(SHARE_ALL).prompt.messages)
        for expected in (Q7, "PREVIOUS_ANSWER_SENTINEL", "PAYMENT_SENTINEL", "TICKETS_SENTINEL"):
            self.assertIn(expected, prompt)
        self.assertNotIn("RAW_TRANSCRIPT_SENTINEL", prompt)

    def test_recent_context_off_sends_no_history_or_previous_answer(self):
        prompt = repr(self.prepare(replace(SHARE_ALL, recent_context=False)).prompt.messages)
        self.assertNotIn("PREVIOUS_ANSWER_SENTINEL", prompt)
        self.assertNotIn("<conversation_history>", prompt)
        self.assertIn("PAYMENT_SENTINEL", prompt)

    def test_professional_records_off_sends_no_records(self):
        prepared = self.prepare(replace(SHARE_ALL, professional_records=False))
        prompt = repr(prepared.prompt.messages)
        self.assertNotIn("PAYMENT_SENTINEL", prompt)
        self.assertNotIn("TICKETS_SENTINEL", prompt)
        self.assertIn("PREVIOUS_ANSWER_SENTINEL", prompt)

    def test_unrelated_question_gets_no_previous_turn(self):
        prompt = repr(self.prepare(SHARE_ALL, question="How does Flutter render a long list?").prompt.messages)
        self.assertNotIn("PREVIOUS_ANSWER_SENTINEL", prompt)
        self.assertNotIn(Q7, prompt)

    def test_previous_answer_is_bounded(self):
        prompt = repr(self.prepare(SHARE_ALL, answer="Long sentence. " * 400).prompt.messages)
        self.assertLess(prompt.count("Long sentence."), 120)

    def test_missing_evidence_is_reported_deterministically(self):
        from interview_copilot.adaptive_question import AnswerStyle
        from interview_copilot.rag.professional_grounding import prepare_grounding
        evidence = lambda question, included: prepare_grounding(
            understand_question(question), (), included, False, AnswerStyle.NATURAL,
        ).diagnostics()["professional_evidence"]
        self.assertEqual(evidence(Q7_ASR, ()), "unavailable")
        self.assertEqual(evidence(Q7, CANDIDATE.records), "included")
        self.assertEqual(evidence("How does Flutter render a long list?", ()), "not_requested")


def work(identifier, title, organization, period, details):
    return ProfessionalRecord(identifier, "experience", title, ("mobile",), (), details, (), organization, title, False,
                              period=period)


def client(identifier, name, period, bullets):
    return work(identifier, f"Mobile Developer — client project: {name}", "Agency", period,
                f"Client project for {name}, delivered through Agency.\n{bullets}")


CAREER = CandidateProfile("Fixture", "Mobile developer", (
    *(ProfessionalRecord(f"skill-{n}", "professional_skill", name, ("mobile",), (), f"Uses {name} daily.", (), "", "", False)
      for n, name in enumerate(("Flutter / Dart", "Kotlin / Swift", "Firebase", "React", "Python / Node.js", "Git"))),
    client("client-old", "OldBank", "May 2022 – Nov 2022", "• Built backend integrations for payments."),
    work("agency", "Mobile Developer / Full-stack Developer", "Agency", "May 2022 – May 2025",
         "Remote. Employer for the client projects OldBank, Tickets, Savings and Theatre, delivered through Agency."),
    client("client-tickets", "Tickets", "May 2023 – May 2024", "• Migrated native Swift and Kotlin applications to Flutter."),
    client("client-savings", "Savings", "Dec 2022 – Apr 2023", "• Built Firebase authentication and push notifications."),
    client("client-theatre", "Theatre", "Apr 2024 – Apr 2025", "• Developed a Flutter application end to end."),
    work("current", "Software Engineer", "NowCo", "Jun 2025 · Present",
         "Developed cross-platform features.\n• Applied modular design.\n• Integrated REST APIs.\n• Wrote tests."),
))
EXPERIENCES = {record.id for record in CAREER.records if record.kind == "experience"}


class CareerSelectionTests(unittest.TestCase):
    def included(self, question, sharing=SHARE_ALL, earlier=(), **recent):
        prepared = session(sharing, CAREER).prepare((*earlier, final("q", question, 5)), **recent)
        return prepared.prompt.professional, prepared.prompt.messages[-1]["content"]

    def test_broad_question_includes_current_role_and_the_whole_career_within_budget(self):
        for question in (Q7, "Tell me about your experience.", "Walk me through your background.",
                         "What kinds of projects have you worked on?", "Tell me about your career as a mobile developer."):
            with self.subTest(question):
                context, prompt = self.included(question)
                ids = [record.id for record in context.included]
                self.assertEqual(ids[0], "current")
                self.assertEqual(ids[:6], ["current", "agency", "client-theatre", "client-tickets", "client-savings", "client-old"])
                self.assertLessEqual(context.tokens, context.budget)
                self.assertEqual(context.budget, 800)
                self.assertIn('"employer":"Agency","client":"Tickets"', prompt)
                self.assertEqual(prompt.count("delivered through Agency"), 1)  # only the employer record says it

    def test_named_employer_client_or_topic_keeps_focused_retrieval(self):
        for question, expected in (("What did you do at Tickets?", "client-tickets"),
                                   ("What was your role at OldBank?", "client-old"),
                                   ("Tell me about your Flutter migration project.", "client-tickets"),
                                   ("Tell me about your experience with Firebase.", "client-savings")):
            with self.subTest(question):
                context, _ = self.included(question)
                ids = {record.id for record in context.included}
                self.assertIn(expected, ids)
                self.assertEqual(ids & EXPERIENCES, {expected})  # a relevant skill may join; other roles do not
                self.assertEqual(context.budget, 600)

    def test_skills_question_does_not_send_the_career(self):
        context, _ = self.included("What technologies do you know?")
        self.assertFalse(EXPERIENCES & {record.id for record in context.included})

    def test_follow_up_keeps_the_career_of_the_earlier_broad_question(self):
        context, prompt = self.included(Q8, earlier=(final("7", Q7, 1),), recent_question=Q7, recent_answer="PRIOR_ANSWER")
        self.assertEqual(EXPERIENCES, {record.id for record in context.included})
        self.assertIn("PRIOR_ANSWER", prompt)

    def test_records_off_and_recent_context_off_still_send_nothing(self):
        context, prompt = self.included(Q8, replace(SHARE_ALL, professional_records=False), earlier=(final("7", Q7, 1),),
                                        recent_question=Q7, recent_answer="PRIOR_ANSWER")
        self.assertFalse(context.included)
        self.assertNotIn("NowCo", prompt)
        context, prompt = self.included(Q8, replace(SHARE_ALL, recent_context=False), earlier=(final("7", Q7, 1),),
                                        recent_question=Q7, recent_answer="PRIOR_ANSWER")
        self.assertNotIn("PRIOR_ANSWER", prompt)
        self.assertNotIn("<conversation_history>", prompt)
        self.assertIn("NowCo", prompt)

    def test_compact_evidence_leaves_the_stored_record_unchanged(self):
        record = next(record for record in CAREER.records if record.id == "client-tickets")
        self.assertTrue(record.details.startswith("Client project for Tickets, delivered through Agency."))
        self.assertNotIn("delivered through", record.as_evidence())
        self.assertIn('"employer":"Agency","client":"Tickets"', record.as_evidence())


class RecentAnswerTriggerTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_a_completed_answer_of_the_same_generation_is_kept_and_no_translation(self):
        captured, finished = [], asyncio.Event()

        async def generate(snapshot, metrics, publish):
            captured.append((metrics.recent_question, metrics.recent_answer))
            publish(QuestionNormalized("Interpreted " + snapshot[-1].segment_id))
            finished.set()
            yield "English answer " + snapshot[-1].segment_id + "."

        config = GenerationConfiguration("mobile", "fixture-model", "natural", "B2", "adaptive", provider="anthropic")
        trigger = GenerationTrigger(ConversationContextManager(), None, LiveTerminal(), pipeline_stream=generate,
                                    output=JsonSessionOutput(StringIO(), StringIO()), configuration=config)
        self.addAsyncCleanup(trigger.close)
        first = final("one", "First question?", 100)
        self.assertTrue(trigger.request((first,), request_id="a"))
        await asyncio.wait_for(finished.wait(), 1)
        await asyncio.sleep(0.05)
        finished.clear()
        self.assertTrue(trigger.request((first, final("two", "Which one?", 200)), request_id="b"))
        await asyncio.wait_for(finished.wait(), 1)
        self.assertEqual(captured, [(None, None), ("Interpreted one", "English answer one.")])


if __name__ == "__main__":
    unittest.main()
