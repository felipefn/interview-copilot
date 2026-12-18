import io
import json
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from time import perf_counter
from unittest.mock import Mock, patch

from interview_copilot.config import Settings
from interview_copilot.conversation import ConversationContextManager
from interview_copilot.question_understanding import (
    TechnicalVocabulary, interpretation_lines, run_understand,
)
from interview_copilot.rag.answer import AnswerRetrieval
from interview_copilot.rag.live_answer import LiveAnswerSession, stream_live_answer
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]
PROFILES = load_profiles(ROOT / "knowledge")
VOCABULARY = ROOT / "knowledge/vocabulary"
DATASET = ROOT / "tests/fixtures/question_understanding.jsonl"


class QuestionUnderstandingTests(unittest.TestCase):
    def test_dataset_documents_expected_actions_and_preserves_every_original(self):
        vocabularies = {key: TechnicalVocabulary.load(VOCABULARY, profile) for key, profile in PROFILES.items()}
        fixture = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(fixture), len({row["id"] for row in fixture}))
        self.assertEqual({row["profile"] for row in fixture}, set(PROFILES))
        for row in fixture:
            with self.subTest(case=row["id"]):
                result = vocabularies[row["profile"]].interpret(row["transcript"], row["history"])
                self.assertEqual(result.original, row["transcript"])
                self.assertEqual(result.interpreted, row["expected"])
                self.assertEqual(any(c.applied for c in result.corrections), row["expected"] != row["transcript"])
                for correction in result.corrections:
                    self.assertEqual(result.original[correction.start:correction.end], correction.original)
                    self.assertTrue(correction.reason)

    def test_live_mobile_misrecognitions_are_corrected_without_touching_ordinary_block(self):
        vocabulary = TechnicalVocabulary.load(VOCABULARY, PROFILES["mobile"])
        cases = {
            "How would you manage state in a large flotter application?": "How would you manage state in a large Flutter application?",
            "Why would you choose block over provider or river pod?": "Why would you choose BLoC over provider or Riverpod?",
            "What is a stainless widget?": "What is a StatelessWidget?",
            "Our app has Janquin scrolling long lists.": "Our app has jank in scrolling long lists.",
            "When would you write native code in codlin or Swift?": "When would you write native code in Kotlin or Swift?",
            "This would block the main thread.": "This would block the main thread.",
            "How would you manage state in a large flutter application?": "How would you manage state in a large Flutter application?",
            "How would you design offline first synchronization?": "How would you design offline-first synchronization?",
            "How do isolates work in DARD and Flutter?": "How do isolates work in Dart and Flutter?",
            "How do dark isolates pass messages?": "How do Dart isolates pass messages?",
            "How do you migrate an existing native mobile application to flotter?": "How do you migrate an existing native mobile application to Flutter?",
            "How does dart communicate with Flutter plugins?": "How does Dart communicate with Flutter plugins?",
            "How does fluttering hot reload work in Dart?": "How does Flutter hot reload work in Dart?",
            "How do you use a method, channel in Flutter?": "How do you use a MethodChannel in Flutter?",
            "How do you spell DARD?": "How do you spell DARD?",
            "The flag is fluttering next to the Flutter logo.": "The flag is fluttering next to the Flutter logo.",
            "What does flotter mean?": "What does flotter mean?",
            "Could you compare each method, channel, and vendor in Flutter?": "Could you compare each method, channel, and vendor in Flutter?",
            "Which method, channel should we choose?": "Which method, channel should we choose?",
            "What does the Flutter plugin do with `method, channel`?": "What does the Flutter plugin do with `method, channel`?",
        }
        for original, expected in cases.items():
            with self.subTest(original=original):
                result = vocabulary.interpret(original)
                self.assertEqual(result.interpreted, expected)
                self.assertEqual(result.original, original)

    def test_competing_supported_rules_do_not_overwrite_the_transcript(self):
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work)
            (directory / "shared.toml").write_text("", encoding="utf-8")
            for area, canonical, cue in (("mobile", "FirstKit", "Flutter"), ("ai", "SecondKit", "Python")):
                (directory / f"{area}.toml").write_text(
                    f'[[terms]]\ncanonical = "{canonical}"\nerrors = ["kit"]\ncues = ["{cue}"]\n', encoding="utf-8",
                )
            text = "Can Flutter and Python use the kit?"
            hybrid = TechnicalVocabulary.load(directory, PROFILES["hybrid"]).interpret(text)
            mobile = TechnicalVocabulary.load(directory, PROFILES["mobile"]).interpret(text)
        self.assertEqual(hybrid.interpreted, text)
        self.assertEqual(len(hybrid.corrections), 2)
        self.assertTrue(all(not c.applied and "multiple supported" in c.reason for c in hybrid.corrections))
        self.assertEqual(mobile.interpreted, "Can Flutter and Python use the FirstKit?")

    def test_cli_can_disable_normalization_even_with_no_vocabulary(self):
        question = "Which Flutter plugin uses a method chanel?"
        terminal = io.StringIO()
        with chdir(ROOT), redirect_stdout(terminal):
            self.assertEqual(run_understand([question, "--profile", "mobile", "--no-normalization",
                                            "--vocabulary-dir", "unused"]), 0)
        self.assertIn(question, terminal.getvalue())
        self.assertNotIn("[corrected]", terminal.getvalue())

    def test_suggestion_only_has_a_reason_visible_in_the_terminal(self):
        question = TechnicalVocabulary.load(VOCABULARY, PROFILES["ai"]).interpret("What is laura?")
        log = "\n".join(interpretation_lines(question))
        self.assertIn("[kept original] 'laura' -> 'LoRA' (no independent technical cue)", log)
        self.assertEqual(question.interpreted, question.original)


class LiveUnderstandingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = Settings("http://127.0.0.1:1234/v1", "fixture", "token", 0.4, 384, 5, 120, 0, False)
        self.runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "fixture")

    def test_only_approved_corrections_reach_retrieval_and_prompt(self):
        raw = "  How do you use method, channel in Flutter?  "
        context = ConversationContextManager()
        event = TranscriptionEvent("partial", "1", raw, 100)
        context.apply(event)
        technical = Mock(return_value=AnswerRetrieval("bm25"))
        mobile = PROFILES["mobile"]
        session = LiveAnswerSession(self.settings, mobile, self.runtime, technical,
                                    vocabulary=TechnicalVocabulary.load(VOCABULARY, mobile))
        prepared = session.prepare(context.snapshot())
        self.assertEqual(context.snapshot(), (event,))
        self.assertEqual(prepared.interpretation.original, raw)
        technical.assert_called_once_with("  How do you use MethodChannel in Flutter?  ")
        self.assertIn("How do you use MethodChannel in Flutter?", prepared.prompt.messages[1]["content"])
        technical.reset_mock()
        ambiguous = session.prepare((TranscriptionEvent("final", "2", "What does block mean?", 200),))
        technical.assert_called_once_with("What does block mean?")
        self.assertFalse(ambiguous.interpretation.corrections[0].applied)

    def test_follow_up_can_retrieve_normalized_prior_turn_without_altering_prompt_history(self):
        prior = "How does git re bass affect commits?"
        current = "And how would you test it?"
        technical = Mock(return_value=AnswerRetrieval("bm25"))
        profile = PROFILES["hybrid"]
        session = LiveAnswerSession(self.settings, profile, self.runtime, technical,
                                    vocabulary=TechnicalVocabulary.load(VOCABULARY, profile))
        prepared = session.prepare((TranscriptionEvent("final", "1", prior, 100),
                                    TranscriptionEvent("partial", "2", current, 200)))
        self.assertEqual([call.args[0] for call in technical.call_args_list],
                         [current, f"{current}\nHow does Git rebase affect commits?"])
        self.assertIn(prior, prepared.prompt.messages[1]["content"])
        self.assertIn('"technical_interpretation":"How does Git rebase affect commits?"', prepared.prompt.messages[1]["content"])
        self.assertIn(current, prepared.prompt.messages[1]["content"])
        self.assertEqual(prepared.history_interpretation.original, prior)

    async def test_stream_reports_both_versions_and_timing_without_an_extra_model_request(self):
        question = "How do you use method chanel in Flutter?"
        profile = PROFILES["mobile"]
        session = LiveAnswerSession(self.settings, profile, self.runtime, None,
                                    vocabulary=TechnicalVocabulary.load(VOCABULARY, profile))
        prepared = session.prepare((TranscriptionEvent("final", "1", question, 100),))

        async def respond(messages, metrics):
            yield "Use a platform channel."

        client = Mock()
        client.astream_messages.side_effect = respond
        log = []
        pieces = [piece async for piece in stream_live_answer(prepared, client, perf_counter(), log.append)]
        client.astream_messages.assert_called_once()
        self.assertEqual(pieces, ["Use a platform channel."])
        joined = "\n".join(log)
        self.assertIn("[question original] " + question, joined)
        self.assertIn("[question interpreted] How do you use MethodChannel in Flutter?", joined)
        self.assertIn("question understanding=", joined)

    def test_live_without_normalizer_uses_original(self):
        query = "What does a Flutter method chanel do?"
        technical = Mock(return_value=AnswerRetrieval("bm25"))
        session = LiveAnswerSession(self.settings, PROFILES["mobile"], self.runtime, technical)
        prepared = session.prepare((TranscriptionEvent("final", "1", query, 100),))
        technical.assert_called_once_with(query)
        self.assertIsNone(prepared.interpretation)
        self.assertIsNotNone(prepared.understanding_ms)  # Local intent analysis is still available.


if __name__ == "__main__":
    unittest.main()
