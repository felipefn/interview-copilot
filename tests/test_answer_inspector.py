import asyncio
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from time import perf_counter

import httpx2

from interview_copilot.config import Settings
from interview_copilot.conversation import ConversationContextManager
from interview_copilot.live import GenerationTrigger, InspectionSettings, LiveTerminal
from interview_copilot.live_protocol import JsonSessionOutput
from interview_copilot.llm.client import LLMClient
from interview_copilot.rag.hybrid import HybridOptions, HybridRetriever
from interview_copilot.rag.ingestion import Chunk
from interview_copilot.rag.inspection import GenerationInspection, export_inspection, observe
from interview_copilot.rag.live_answer import LiveAnswerSession, stream_live_answer
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.retrieval import SearchHit, SearchResults
from interview_copilot.rag.search import RetrievalResult
from interview_copilot.rag.token_count import EstimatedTokenCounter, LMStudioTokenCounter, TokenRuntime
from interview_copilot.question_understanding import TechnicalVocabulary
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]
SECRET = "FICTIONAL_SECRET_KEY_ONLY_FOR_TEST"
PROFILE = load_profiles(ROOT / "knowledge")["mobile"]
SETTINGS = Settings("http://127.0.0.1:1234/v1", "fixture", SECRET, 0, 384, 5, 120, 0, False)


def make_inspector():
    return GenerationInspection("fixture-session", "q1", "g1", {"estimated_complexity": None},
                                "mobile", "natural", SECRET, requested_strategy="bm25")


def fixture_hit(id, text, score=2.0):
    return SearchHit(Chunk(f"{id}.md", "Fixture " + id, "mobile", "Fixture", None,
                           ("mobile",), id, text, "Fixture section"), score)


class InspectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_observing_live_pipeline_preserves_prompt_and_captures_visible_wire_content(self):
        hit = fixture_hit("channels", "MethodChannel in Flutter exchanges asynchronous requests and replies.")
        hit = replace(hit, chunk=replace(hit.chunk, title="Flutter MethodChannel Overview"))
        duplicate = fixture_hit("duplicate", hit.chunk.content, 0.25)
        duplicate = replace(duplicate, chunk=replace(duplicate.chunk, title="Flutter MethodChannel Overview"))
        runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "fixture")
        session = LiveAnswerSession(
            SETTINGS, PROFILE, runtime, lambda _: RetrievalResult("bm25", (hit, duplicate)),
            vocabulary=TechnicalVocabulary.load(ROOT / "knowledge/vocabulary", PROFILE),
        )
        events = (TranscriptionEvent("final", "one", "How do you use method chanel in Flutter?", 100),)
        baseline = session.prepare(events)
        inspector = make_inspector()
        prepared = session.prepare(events, inspector=inspector)
        self.assertEqual(prepared.prompt.messages, baseline.prompt.messages)
        self.assertEqual(prepared.prompt.technical, baseline.prompt.technical)
        self.assertEqual(inspector.question["original"], events[0].text)
        self.assertEqual(inspector.question["interpreted"], "How do you use MethodChannel in Flutter?")
        self.assertTrue(inspector.question["corrections"][0]["applied"])
        self.assertIsNone(inspector.question["estimated_complexity"])
        self.assertEqual(inspector.retrieval["queries"][0]["text"], inspector.question["interpreted"])
        self.assertEqual(inspector.retrieval["queries"][0]["candidates"][1]["score"], 0.25)
        self.assertEqual(inspector.retrieval["chunks"][1]["context_reason"], "duplicate_text")
        self.assertEqual(inspector.retrieval["chunks"][0]["included_text"], hit.chunk.content)

        def reply(request):
            self.assertEqual(request.headers["Authorization"], f"Bearer {SECRET}")
            self.assertEqual(json.loads(request.content)["system_prompt"], prepared.prompt.messages[0]["content"])
            data = [
                {"type": "chat.start", "model_instance_id": "actual"},
                {"type": "reasoning.delta", "content": "FICTITIOUS_PRIVATE_REASONING"},
                {"type": "message.delta", "content": "<thi"},
                {"type": "message.delta", "content": "nk>FICTITIOUS_INLINE_REASON"},
                {"type": "message.delta", "content": "ING</think>{\"fixture\":\"" + SECRET[:20]},
                {"type": "message.delta", "content": SECRET[20:] + "\"}<cita"},
                {"type": "message.delta", "content": "tions>E1</citations>"},
                {"type": "chat.end", "result": {"stats": {
                    "input_tokens": 123, "total_output_tokens": 34, "reasoning_output_tokens": 3,
                    "time_to_first_token_seconds": 0.3,
                }}},
            ]
            return httpx2.Response(200, headers={"Content-Type": "text/event-stream"},
                                   content="".join(f"data: {json.dumps(item)}\n\n" for item in data).encode())

        client = LLMClient(SETTINGS)
        client.__dict__["_async_http"] = httpx2.AsyncClient(transport=httpx2.MockTransport(reply), **client._http_options())
        try:
            visible = "".join([piece async for piece in stream_live_answer(
                prepared, client, perf_counter(), None, inspector=inspector,
            )])
        finally:
            await client.aclose()
        self.assertEqual(visible, '{"fixture":"' + SECRET + '"}')
        captured = inspector.to_json()
        self.assertNotIn(SECRET, captured)
        self.assertNotIn("FICTITIOUS_PRIVATE_REASONING", captured)
        self.assertNotIn("FICTITIOUS_INLINE_REASONING", captured)
        report = json.loads(captured)
        self.assertEqual(report["output"]["processed_text"], '{"fixture":"[redacted]"}')
        self.assertTrue(report["output"]["raw_visible_model_text"].endswith("<citations>E1</citations>"))
        self.assertEqual(report["retrieval"]["cited_chunk_ids"], ["channels"])
        self.assertEqual(report["tokens"]["input"], {"tokens": 123, "quality": "backend_reported"})
        self.assertEqual(report["tokens"]["budget_input"]["quality"], "estimated")
        self.assertEqual(report["latency_ms"]["backend_ttft"], 300)
        self.assertIsNone(report["latency_ms"]["prefill"])
        self.assertIsNone(report["latency_ms"]["decoding"])
        self.assertIsNone(report["prompt"]["rendered_prompt"])
        self.assertEqual(report["model"]["reported_model"], "actual")
        self.assertEqual(report["model"]["provider"], "lm-studio")
        self.assertEqual(report["model"]["endpoint"], "http://127.0.0.1:1234/api/v1/chat")

    def test_hybrid_observes_pre_cut_rrf_and_original_scores(self):
        one, two, three = (fixture_hit(id, id, score) for id, score in (("a", 9.0), ("b", 7.0), ("c", 1.0)))

        class Retriever:
            def __init__(self, hits):
                self.hits = hits

            def search(self, *args, **kwargs):
                return SearchResults(self.hits, 3)

        retriever = HybridRetriever(Retriever((one, two)), Retriever((three, two)), HybridOptions())
        expected = retriever.search("fixture", top_k=1).hits
        inspector = make_inspector()
        with observe(inspector):
            result = retriever.search("fixture", top_k=1)
            inspector.record_query("fixture", RetrievalResult("hybrid", result.hits))
        self.assertEqual(result.hits, expected)
        self.assertEqual(result.hits[0].chunk.id, "b")
        ranked = inspector.queries[0]["candidates"]
        self.assertEqual(len(ranked), 3)
        self.assertEqual(ranked[0]["rrf_rank"], 1)
        self.assertEqual(ranked[0]["bm25"], {"score": 7.0, "rank": 2})
        self.assertEqual(ranked[0]["semantic"], {"score": 7.0, "rank": 2})
        self.assertEqual(ranked[1]["discard_reason"], "outside_query_top_k")

    def test_sdk_rendering_is_reused_without_extra_model_calls(self):
        class Tokenizer:
            calls = 0

            def apply_prompt_template(self, chat):
                self.calls += 1
                return "rendered: " + json.dumps(chat)

            def tokenize(self, text):
                return text.split()

        tokenizer = Tokenizer()
        session = LiveAnswerSession(SETTINGS, PROFILE, TokenRuntime(LMStudioTokenCounter(tokenizer), 8192, "fixture"), None)
        snapshot = (TranscriptionEvent("final", "a", "Explain Flutter widgets.", 1),)
        baseline = session.prepare(snapshot)
        calls = tokenizer.calls
        inspector = make_inspector()
        observed = session.prepare(snapshot, inspector=inspector)
        self.assertEqual(tokenizer.calls, calls * 2)
        self.assertEqual(baseline.prompt.messages, observed.prompt.messages)
        self.assertIn("Explain Flutter widgets.", inspector.prompt["rendered_prompt"])
        self.assertEqual(inspector.retrieval["empty_reason"], "technical_retrieval_disabled")

    async def test_cancelled_and_repeated_generations_get_separate_opt_in_frames(self):
        context = ConversationContextManager()
        context.apply(TranscriptionEvent("final", "one", "Fixture question.", 0))
        output = io.StringIO()
        first_yield = asyncio.Event()
        invocations = 0

        async def answer(snapshot, metrics, emit):
            nonlocal invocations
            invocations += 1
            if metrics.inspector is not None:
                metrics.inspector.raw.append("Fixture portion")
            yield "Fixture portion"
            if invocations == 1:
                first_yield.set()
                await asyncio.Future()

        trigger = GenerationTrigger(context, None, LiveTerminal(), pipeline_stream=answer,
                                    output=JsonSessionOutput(output, io.StringIO()),
                                    inspection=InspectionSettings("mobile", "natural", "bm25", SECRET))
        trigger.request(classification="direct question")
        async with asyncio.timeout(2):
            await first_yield.wait()
            trigger.cancel("cancel")
            while not any("answer.inspection" in line for line in output.getvalue().splitlines()):
                await asyncio.sleep(0)
            trigger.request()
            while trigger.active:
                await asyncio.sleep(0)
            await trigger.close()
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        documents = {}
        for event in events:
            if event["type"] == "answer.inspection":
                documents.setdefault(event["generation_id"], []).append(event["payload"]["text"])
        first, second = [json.loads("".join(documents[id])) for id in ("g1", "g2")]
        self.assertEqual(first["status"], "cancelled")
        self.assertEqual(second["status"], "completed")
        self.assertEqual(first["question_id"], second["question_id"])
        self.assertEqual(first["question"]["classification"], "direct question")
        self.assertEqual(first["output"]["raw_visible_model_text"], "Fixture portion")
        self.assertLess(next(i for i, e in enumerate(events) if e["type"] == "answer.cancelled"),
                        next(i for i, e in enumerate(events) if e["type"] == "answer.inspection"))

        output = io.StringIO()
        trigger = GenerationTrigger(context, None, LiveTerminal(), pipeline_stream=answer,
                                    output=JsonSessionOutput(output, io.StringIO()))
        trigger.request()
        while trigger.active:
            await asyncio.sleep(0)
        await trigger.close()
        self.assertNotIn("answer.inspection", output.getvalue())

    def test_api_key_redaction_covers_both_prompt_and_direct_json_text(self):
        inspector = make_inspector()
        inspector.secret = 'fictional<key"with-delimiters>'
        inspector.question["original"] = inspector.secret
        inspector.prompt["messages"] = [
            {"role": "user", "content": r'fictional\u003ckey\"with-delimiters\u003e'},
        ]
        captured = json.loads(inspector.to_json())
        self.assertEqual(captured["question"]["original"], "[redacted]")
        self.assertEqual(captured["prompt"]["messages"][0]["content"], "[redacted]")

    def test_export_is_private_and_does_not_replace_an_existing_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "generation.json"
            export_inspection(path, '{"fixture":true}')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                export_inspection(path, '{"overwritten":true}')
            self.assertEqual(json.loads(path.read_bytes()), {"fixture": True})


if __name__ == "__main__":
    unittest.main()
