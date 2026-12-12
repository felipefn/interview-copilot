import asyncio
import json
import unittest
from contextlib import aclosing
from pathlib import Path
from unittest.mock import Mock

from interview_copilot.adaptive_question import AnswerStyle
from interview_copilot.config import Settings
from interview_copilot.rag.inspection import GenerationInspection
from interview_copilot.rag.live_answer import LiveAnswerSession, stream_live_answer
from interview_copilot.rag.professional import load_candidate
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "evaluation/professional-grounding"
CASES = {case["id"]: case for case in map(json.loads, (FIXTURES / "dataset.jsonl").read_text().splitlines())}


def prepare(case, *, candidate=None, style=AnswerStyle.NATURAL, override_candidate=False):
    if not override_candidate and case.get("candidate", True):
        candidate = load_candidate(FIXTURES / "candidate.toml")
    config = Settings("http://127.0.0.1:1234/v1", "fixture", "fixture_secret", 0, 384, 8, 120, 0, False)
    profile = load_profiles(ROOT / "knowledge")[case["profile"]]
    runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "fixture")
    session = LiveAnswerSession(
        config, profile, runtime, None, candidate=candidate,
        job_description=(FIXTURES / "job-fictional.md").read_text(), style=style,
    )
    inspector = GenerationInspection("test", "case", "generation", {}, profile.id, style.value, config.api_key)
    turn = (TranscriptionEvent("final", "one", case["question"], 0),)
    return session.prepare(turn, inspector=inspector), inspector


class GroundingTests(unittest.TestCase):
    def test_synthetic_matrix_uses_admissible_records_only(self):
        included = {"confirmed": ["test-field-queue"], "partial": ["partial-search"],
                    "learning": ["study-kotlin"], "no-metric": ["test-map-rollback"]}
        for case in CASES.values():
            with self.subTest(case=case["id"]):
                result, inspector = prepare(case)
                facts = result.prompt.grounding
                self.assertEqual(facts.mode, case["expected"])
                self.assertEqual([record.id for record in facts.included], included.get(case["id"], []))
                data = json.loads(inspector.to_json())
                self.assertEqual(data["professional_grounding"]["decision"], case["expected"])
                self.assertNotIn("VACANCY_ONLY_SENTINEL", repr(result.prompt.messages))
                self.assertNotIn("Asteria", repr(result.prompt.messages))
                self.assertNotIn("DRAFT_ONLY_SENTINEL", repr(result.prompt.messages))
                if not facts.included:
                    self.assertNotIn("<professional_context>", repr(result.prompt.messages))

    def test_fictional_candidate_record_remains_visible_only_as_a_diagnostic_id(self):
        candidate = load_candidate(ROOT / "professional/examples/candidate-fictional.toml")
        case = {"profile": "mobile", "question": "Tell me about a time you handled Flutter offline synchronization."}
        result, inspector = prepare(case, candidate=candidate, override_candidate=True)
        data = json.loads(inspector.to_json())["professional_grounding"]
        self.assertEqual(data["decision"], "insufficient_hypothetical")
        self.assertTrue(any(r["id"] == "fictional-offline" and r["fictional"] for r in data["retrieved"]))
        self.assertNotIn("fictional-offline", repr(result.prompt.messages))

    def test_learning_and_skill_do_not_grant_a_past_story(self):
        for profile, topic, record in (("mobile", "Kotlin coroutines", "study-kotlin"), ("ai", "SQL query analysis", "skill-sql")):
            case = {"profile": profile, "question": f"Tell me about a time you used {topic} in production."}
            with self.subTest(topic=topic):
                result, inspector = prepare(case)
                self.assertEqual(result.prompt.grounding.mode, "insufficient_hypothetical")
                self.assertIn(record, [r["id"] for r in inspector.professional_grounding["retrieved"]])
                self.assertNotIn(record, repr(result.prompt.messages))

    def test_partial_outcome_does_not_replace_a_separate_substantive_question(self):
        case = dict(CASES["partial"])
        case["question"] += " How would you design a backoff policy?"
        result, _ = prepare(case)
        self.assertEqual(result.prompt.grounding.mode, "confirmed_example_partial")
        self.assertIsNone(result.prompt.grounding.structured_answer())

    def test_alerts_are_non_blocking_and_do_not_repeat_unverified_amounts(self):
        result, inspector = prepare(CASES["no-metric"])
        inspector.visible = ["I reduced startup time by 35%."]
        inspector.record_grounding_output(result.prompt.grounding, True)
        data = json.loads(inspector.to_json())["professional_grounding"]
        self.assertEqual(data["alerts"], ["measurement_not_matched_to_included_records"])
        self.assertNotIn("35", json.dumps(data))
        self.assertIn("35%", inspector.visible[0])


class GroundedStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_hypothetical_disclosure_is_emitted_once_and_raw_stays_original(self):
        result, inspector = prepare(CASES["missing"], style=AnswerStyle.TALKING_POINTS)
        client = Mock()

        async def chunks(messages, metrics):
            yield "  "
            yield '- **Prepare the rollback**.'
            yield "\n- **Check the baseline**."

        client.astream_messages.side_effect = chunks
        pieces = [piece async for piece in stream_live_answer(result, client, 0, None, inspector=inspector)]
        output = "".join(pieces)
        self.assertEqual(output.count("Evidence gap"), 1)
        self.assertTrue(next(piece for piece in pieces if piece.strip()).startswith("- **Evidence gap**"))
        self.assertNotIn("Evidence gap", "".join(inspector.raw))
        self.assertTrue(inspector.professional_grounding["disclosure_emitted"])

    async def test_confirmed_excerpt_paths_do_not_request_a_model(self):
        for key in ("confirmed", "partial", "no-metric"):
            with self.subTest(case=key):
                result, inspector = prepare(CASES[key])
                client = Mock()
                output = "".join([piece async for piece in stream_live_answer(result, client, 0, None, inspector=inspector)])
                client.astream_messages.assert_not_called()
                record, = result.prompt.grounding.included
                self.assertIn(record.details, output)
                for fact in record.results:
                    self.assertIn(fact, output)
                self.assertFalse(inspector.raw)
                self.assertEqual(inspector.professional_grounding["delivery"], "confirmed_excerpt")
                self.assertEqual(inspector.professional_grounding["disclosure_emitted"], key != "confirmed")

    async def test_cancellation_of_incomplete_wrapper_does_not_send_disclosure(self):
        result, inspector = prepare(CASES["missing"])
        client = Mock()

        async def chunks(messages, metrics):
            yield '{"answer":"I deployed'
            raise asyncio.CancelledError

        client.astream_messages.side_effect = chunks
        async with aclosing(stream_live_answer(result, client, 0, None, inspector=inspector)) as stream:
            with self.assertRaises(asyncio.CancelledError):
                await anext(stream)
        self.assertFalse(inspector.visible)
        self.assertFalse(inspector.professional_grounding["disclosure_emitted"])
