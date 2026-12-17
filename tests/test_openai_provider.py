import asyncio
import json
import os
import unittest
from contextlib import aclosing, closing, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import httpx2
import openai

from interview_copilot.config import Settings
from interview_copilot.conversation import ConversationContextManager
from interview_copilot.live import GenerationTrigger, LiveTerminal, _read_openai_key
from interview_copilot.live_protocol import GenerationConfiguration, JsonSessionOutput, QuestionNormalized
from interview_copilot.llm.cloud import CloudPermissionError, CloudSharing
from interview_copilot.llm.metrics import StreamMetrics
from interview_copilot.llm.openai_provider import OpenAIError, OpenAIProvider
from interview_copilot.llm.provider import AvailabilityStatus, ContentDelta, GenerationCompleted, GenerationRequest, MetricSource
from interview_copilot.rag.answer import AnswerRetrieval, run_answer
from interview_copilot.rag.embeddings import EmbeddingUnavailableError, LMStudioEmbeddingProvider
from interview_copilot.rag.ingestion import Chunk
from interview_copilot.rag.live_answer import LiveAnswerSession, open_live_answer_session, stream_live_answer
from interview_copilot.rag.professional import load_candidate
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.retrieval import SearchHit
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime, token_runtime
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]
MODEL = "gpt-5.4-mini"
KEY = "test-key-not-a-credential"
ALLOW = CloudSharing(authorized=True, question=True)
MESSAGES = ({"role": "system", "content": "Answer the question."},
            {"role": "user", "content": "How does a hash map work?"})


def settings(**overrides):
    defaults = Settings("http://127.0.0.1:1234/v1", MODEL, "lm-studio", 0.4, 1024, 5, 10, 4, True,
                        generation_provider="openai", openai_max_calls=3)
    return replace(defaults, **overrides)


def sse(kind, **fields):
    data = {"type": kind, "sequence_number": 0, **fields}
    return ("data: " + json.dumps(data) + "\n\n").encode()


DELTA = sse("response.output_text.delta", delta="Hash maps", item_id="msg", content_index=0, output_index=0)
DONE = sse("response.output_text.done", text="Hash maps", item_id="msg", content_index=0, output_index=0)


def terminal(kind="completed", *, usage=True, model=MODEL, **fields):
    response = {
        "id": "response-test", "status": kind, "model": model, "output": [], "service_tier": "default",
        "usage": {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 200}, "output_tokens": 100,
                  "output_tokens_details": {"reasoning_tokens": 20}, "total_tokens": 1100} if usage else None,
        **fields,
    }
    return sse("response." + kind, response=response)


def event_response(payload):
    return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=payload)


def attach_sync(provider, handler):
    transport = httpx2.MockTransport(handler)
    provider.__dict__["_sync"] = openai.OpenAI(api_key=KEY, base_url="https://api.openai.com/v1", max_retries=0,
                                                http_client=httpx2.Client(transport=transport))


def attach_async(provider, handler):
    transport = httpx2.MockTransport(handler)
    provider.__dict__["_async"] = openai.AsyncOpenAI(api_key=KEY, base_url="https://api.openai.com/v1", max_retries=0,
                                                      http_client=httpx2.AsyncClient(transport=transport))


class ProviderTests(unittest.TestCase):
    def test_explicit_completion_and_measured_usage_with_cost_and_limit(self):
        requests = []

        def send(request):
            requests.append(request)
            return event_response(DELTA + DONE + terminal())

        with closing(OpenAIProvider(settings(openai_max_calls=2), ALLOW, api_key=KEY)) as provider:
            attach_sync(provider, send)
            request = GenerationRequest(MESSAGES, replace(provider.options, max_output_tokens=2048))
            metrics = StreamMetrics()
            delta, completed = list(provider.generate(request, metrics))
            self.assertEqual(delta, ContentDelta("Hash maps"))
            self.assertIsInstance(completed, GenerationCompleted)
            self.assertEqual(completed.usage.input.source, MetricSource.MEASURED)
            self.assertEqual(completed.usage.reasoning.value, 20)
            self.assertEqual(metrics.output_tokens, 100)
            self.assertLessEqual(metrics.visible, metrics.total)
            self.assertAlmostEqual(metrics.cloud.estimated_cost_usd, 0.001065)
            with self.subTest("same provider keeps a session subtotal"):
                self.assertEqual(list(provider.stream_messages(MESSAGES, metrics := StreamMetrics())), ["Hash maps"])
                self.assertAlmostEqual(metrics.cloud.session_estimated_cost_usd, 0.002130)
                self.assertEqual(metrics.cloud.calls, 2)
                self.assertEqual(metrics.cloud.priced_calls, 2)
            with self.assertRaisesRegex(OpenAIError, "call limit"):
                list(provider.stream_messages(MESSAGES))
        self.assertEqual(len(requests), 2)
        self.assertEqual(str(requests[0].url), "https://api.openai.com/v1/responses")
        self.assertEqual(requests[0].headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(json.loads(requests[0].content), {
            "input": list(MESSAGES), "model": MODEL, "store": False, "stream": True,
            "max_output_tokens": 1024, "reasoning": {"effort": "none"}, "service_tier": "default",
        })

    def test_configurable_model_omits_unverified_options_and_rates(self):
        def send(request):
            body = json.loads(request.content)
            self.assertEqual(body["model"], "another-text-model")
            for optional in ("reasoning", "service_tier", "temperature", "tools"):
                self.assertNotIn(optional, body)
            self.assertIs(body["store"], False)
            return event_response(DELTA + terminal(model="another-text-model"))

        with closing(OpenAIProvider(settings(model="another-text-model"), ALLOW, api_key=KEY)) as provider:
            attach_sync(provider, send)
            metrics = StreamMetrics()
            self.assertEqual(list(provider.stream_messages(MESSAGES, metrics)), ["Hash maps"])
            self.assertIsNone(metrics.cloud.estimated_cost_usd)
            self.assertIsNone(metrics.cloud.session_estimated_cost_usd)
            self.assertEqual(metrics.cloud.priced_calls, 0)
            self.assertEqual(metrics.cloud.input_tokens, 1000)

    def test_incomplete_streams_do_not_complete_or_retry(self):
        cases = [
            (DONE, "openai_stream_interrupted"),
            (terminal("incomplete", incomplete_details={"reason": "max_output_tokens"}), "openai_output_limit"),
            (terminal("incomplete", incomplete_details={"reason": "content_filter"}), "openai_filtered"),
            (terminal("failed", error={"code": "server_error", "message": KEY}), "openai_server_error"),
            (sse("error", error={"code": "rate_limit_exceeded", "message": KEY}), "openai_rate_limited"),
            (sse("response.refusal.delta", delta=KEY, item_id="msg", content_index=0, output_index=0)
             + terminal(), "openai_filtered"),
        ]
        for ending, code in cases:
            with self.subTest(code), closing(OpenAIProvider(settings(), ALLOW, api_key=KEY)) as provider:
                calls = []
                attach_sync(provider, lambda request: calls.append(request) or event_response(DELTA + ending))
                metrics = StreamMetrics()
                with closing(provider.stream_messages(MESSAGES, metrics)) as stream:
                    self.assertEqual(next(stream), "Hash maps")
                    with self.assertRaises(OpenAIError) as error:
                        next(stream)
                    self.assertEqual(error.exception.code, code)
                    self.assertNotIn(KEY, str(error.exception))
                self.assertIsNone(metrics.completion)
                self.assertEqual(len(calls), 1)
                self.assertEqual(metrics.cloud.calls, 1)
                self.assertIsNotNone(metrics.total)
                if code == "openai_output_limit":
                    self.assertEqual(metrics.cloud.output_tokens, 100)

    def test_missing_usage_is_distinct_from_zero(self):
        with closing(OpenAIProvider(settings(), ALLOW, api_key=KEY)) as provider:
            attach_sync(provider, lambda _: event_response(DELTA + terminal(usage=False)))
            metrics = StreamMetrics()
            list(provider.stream_messages(MESSAGES, metrics))
            self.assertIsNone(metrics.cloud.reasoning_tokens)
            self.assertIsNone(metrics.cloud.estimated_cost_usd)
            self.assertEqual(metrics.cloud.priced_calls, 0)

    def test_availability_classifies_errors_and_does_not_consume_generation_budget(self):
        cases = [
            (401, "invalid_api_key", "openai_authentication_failed"),
            (403, "forbidden", "openai_permission_denied"),
            (404, "model_not_found", "openai_model_unavailable"),
            (429, "insufficient_quota", "openai_quota_exhausted"),
            (429, "rate_limit_exceeded", "openai_rate_limited"),
            (500, "server_error", "openai_server_error"),
        ]
        for status, upstream_code, expected in cases:
            def send(request):
                self.assertEqual(request.method, "GET")
                self.assertEqual(request.url.path, "/v1/models/" + MODEL)
                return httpx2.Response(status, json={"error": {"code": upstream_code, "message": KEY}})

            with self.subTest(expected), closing(OpenAIProvider(settings(), api_key=KEY)) as provider:
                attach_sync(provider, send)
                result = provider.availability()
                self.assertEqual(result.error.code, expected)
                self.assertNotIn(KEY, result.detail)

        def disconnected(request):
            raise httpx2.ConnectError(KEY, request=request)

        with closing(OpenAIProvider(settings(), api_key=KEY)) as provider:
            attach_sync(provider, disconnected)
            self.assertEqual(provider.availability().error.code, "openai_connection_failed")

        def available(request):
            if request.method == "GET":
                return httpx2.Response(200, json={"id": MODEL})
            return event_response(DELTA + terminal())

        with closing(OpenAIProvider(settings(openai_max_calls=1), ALLOW, api_key=KEY)) as provider:
            attach_sync(provider, available)
            self.assertIs(provider.availability().status, AvailabilityStatus.AVAILABLE)
            metrics = StreamMetrics()
            list(provider.stream_messages(MESSAGES, metrics))
            self.assertEqual(metrics.cloud.calls, 1)

    def test_env_credential_missing_and_consent_gate_before_dispatch(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": KEY, "OPENAI_BASE_URL": "https://other.invalid"}):
            provider = OpenAIProvider(settings(generation_endpoint="http://localhost:6666"), ALLOW)
            with closing(provider):
                self.assertEqual(provider._sync.api_key, KEY)
                self.assertEqual(str(provider._sync.base_url), "https://api.openai.com/v1/")
                self.assertEqual(provider._sync.max_retries, 0)
                self.assertEqual(OpenAIProvider(settings(), ALLOW, api_key="").availability().error.code,
                                 "openai_credential_missing")
        for consent in (CloudSharing(question=True), CloudSharing(authorized=True, technical_evidence=True)):
            with self.subTest(consent):
                provider = OpenAIProvider(settings(), consent, api_key=KEY)
                attach_sync(provider, lambda _: self.fail("Dispatch without consent"))
                with closing(provider), self.assertRaises(CloudPermissionError):
                    list(provider.generate(GenerationRequest(MESSAGES, provider.options)))

        with closing(OpenAIProvider(settings(), ALLOW, api_key=KEY)) as provider:
            attach_sync(provider, lambda _: self.fail("Dispatch of a non-text request"))
            audio = [{"type": "input_audio", "input_audio": {"data": "fixture", "format": "wav"}}]
            with self.assertRaisesRegex(OpenAIError, "rejected"):
                list(provider.stream_messages([{"role": "user", "content": audio}]))

    def test_private_credential_frame_leaves_commands_in_pipe(self):
        read_fd, write_fd = os.pipe()
        try:
            os.write(write_fd, (KEY + '\n{"type":"session.start"}\n').encode())
            self.assertEqual(_read_openai_key(read_fd), KEY)
            self.assertEqual(os.read(read_fd, 4096), b'{"type":"session.start"}\n')
        finally:
            os.close(write_fd)
            os.close(read_fd)


class AsyncProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_after_delta_closes_transport_and_counts_one_attempt(self):
        class HoldingStream(httpx2.AsyncByteStream):
            def __init__(self):
                self.waiting = asyncio.Event()
                self.closed = False

            async def __aiter__(self):
                yield DELTA
                self.waiting.set()
                await asyncio.Future()

            async def aclose(self):
                self.closed = True

        hold = HoldingStream()
        calls = []

        def send(request):
            calls.append(request)
            return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, stream=hold)

        async with aclosing(OpenAIProvider(settings(openai_max_calls=1), ALLOW, api_key=KEY)) as provider:
            attach_async(provider, send)
            metrics = StreamMetrics()
            async with aclosing(provider.astream_messages(MESSAGES, metrics)) as stream:
                self.assertEqual(await anext(stream), "Hash maps")
                pending = asyncio.create_task(anext(stream))
                await asyncio.wait_for(hold.waiting.wait(), 1)
                pending.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await pending
            self.assertTrue(hold.closed)
            self.assertEqual(metrics.cloud.calls, 1)
            self.assertIsNone(metrics.completion)
            self.assertIsNone(metrics.cloud.session_estimated_cost_usd)
            async with aclosing(provider.astream_messages(MESSAGES)) as stream:
                with self.assertRaisesRegex(OpenAIError, "call limit"):
                    await anext(stream)
            self.assertEqual(len(calls), 1)

    async def test_live_pipeline_emits_partial_then_failure_and_usage(self):
        session = LiveAnswerSession(settings(), load_profiles(ROOT / "knowledge")["mobile"],
                                    TokenRuntime(EstimatedTokenCounter(), 8192, MODEL), None, sharing=ALLOW)
        answer = session.prepare((TranscriptionEvent("final", "one", "What is a hash map?", 1),))
        timing = []
        delta = sse("response.output_text.delta", delta="A hash map uses a hash function to select a bucket. ",
                    item_id="msg", content_index=0, output_index=0)
        async with aclosing(OpenAIProvider(settings(), ALLOW, api_key=KEY)) as provider:
            attach_async(provider, lambda _: event_response(delta + DONE))
            text = []
            with self.assertRaisesRegex(OpenAIError, "before confirmation"):
                async for piece in stream_live_answer(answer, provider, 0, None, on_timing=timing.append):
                    text.append(piece)
            self.assertIn("hash function", "".join(text))
            self.assertEqual(len(timing), 1)
            self.assertEqual(timing[0].cloud.calls, 1)
            self.assertIsNotNone(timing[0].first_visible_ms)
            self.assertIsNotNone(timing[0].generation_ms)

    async def test_replayed_live_request_never_dispatches_twice_and_context_is_a_prior_question(self):
        context = ConversationContextManager()
        captured = []
        finished = asyncio.Event()

        async def generate(snapshot, metrics, publish):
            captured.append(metrics.recent_question)
            publish(QuestionNormalized("Interpreted " + snapshot[-1].segment_id))
            finished.set()
            yield "Fixture answer."

        config = GenerationConfiguration("mobile", MODEL, "natural", "C1", "adaptive", provider="openai")
        events = StringIO()
        trigger = GenerationTrigger(context, None, LiveTerminal(), pipeline_stream=generate,
                                    output=JsonSessionOutput(events, StringIO()), configuration=config)
        self.addAsyncCleanup(trigger.close)
        question = TranscriptionEvent("final", "one", "First question spoken.", 100)
        self.assertTrue(trigger.request((question,), request_id="first"))
        await asyncio.wait_for(finished.wait(), 1)
        self.assertFalse(trigger.request((question,), request_id="first"))
        finished.clear()
        newer = TranscriptionEvent("final", "two", "How would you test it?", 200)
        self.assertTrue(trigger.request((question, newer), request_id="second"))
        await asyncio.wait_for(finished.wait(), 1)
        self.assertEqual(captured, [None, "Interpreted one"])
        self.assertEqual(events.getvalue().count('"type":"answer.completed"'), 2)


class PrivacyTests(unittest.TestCase):
    def test_routing_never_probes_an_external_tokenizer_or_embedding_endpoint(self):
        cloud = settings(base_url="https://other.invalid/v1", model="unlisted")
        with patch("interview_copilot.rag.token_count._loaded_instance", side_effect=AssertionError):
            with token_runtime(cloud, window_cap=None, estimate_bytes_per_token=3) as runtime:
                self.assertEqual(runtime.context_window, 8192)
                self.assertEqual(runtime.model_id, "unlisted")
        with self.assertRaisesRegex(ValueError, "embeddings endpoint"):
            with open_live_answer_session(ROOT / "knowledge", cloud, profile="hybrid", strategy="hybrid",
                                          top_k=2, no_rag=False, candidate_path=None, job_path=None, sharing=ALLOW):
                self.fail("Started semantic retrieval with an external endpoint")
        with self.assertRaisesRegex(EmbeddingUnavailableError, "embeddings endpoint"):
            LMStudioEmbeddingProvider(cloud)

    def test_live_sharing_filters_each_component_before_prompt_packing(self):
        profile = load_profiles(ROOT / "knowledge")["ai"]
        candidate = load_candidate(ROOT / "evaluation/professional-grounding/candidate.toml")
        runtime = TokenRuntime(EstimatedTokenCounter(), 8192, MODEL)
        technical = Chunk("technical/ai/search.md", "Search fixture", "ai", "fixture", "1", ("ai",), "tech-one",
                          "Search deduplication uses stable request identifiers.", "Search")
        retrieval = AnswerRetrieval("bm25", (SearchHit(technical, 1.0),))
        earlier = TranscriptionEvent("final", "one", "How does search deduplication work? RAW_CONTINUOUS_SPEECH_SENTINEL", 1)
        question = TranscriptionEvent("final", "two", "How would you test it?", 2)
        cases = (
            (ALLOW, (False, False, False)),
            (replace(ALLOW, recent_context=True), (True, False, False)),
            (replace(ALLOW, technical_evidence=True), (False, True, False)),
            (replace(ALLOW, professional_records=True), (False, False, True)),
        )
        behavioral = TranscriptionEvent(
            "final", "three", "Tell me about a time you handled repeated search requests. How would you design a backoff policy?", 3,
        )
        for sharing, (share_history, share_technical, share_work) in cases:
            with self.subTest(sharing):
                session = LiveAnswerSession(settings(), profile, runtime, lambda _: retrieval, candidate=candidate,
                                            job_description="VACANCY_ONLY_SENTINEL", sharing=sharing)
                follow_up = session.prepare((earlier, question), recent_question="PRIOR_QUESTION_SENTINEL")
                behavior = session.prepare((earlier, behavioral))
                self.assertEqual("PRIOR_QUESTION_SENTINEL" in follow_up.prompt.messages[1]["content"], share_history)
                self.assertEqual("stable request identifiers" in follow_up.prompt.messages[1]["content"], share_technical)
                self.assertEqual("partial-search" in behavior.prompt.messages[1]["content"], share_work)
                for result in (follow_up, behavior):
                    self.assertIn("<interview_question>", result.prompt.messages[1]["content"])
                    for private in ("RAW_CONTINUOUS_SPEECH_SENTINEL", "VACANCY_ONLY_SENTINEL", "DRAFT_ONLY_SENTINEL"):
                        self.assertNotIn(private, repr(result.prompt.messages))

    def test_rag_answer_dispatches_only_authorized_content_and_reports_usage(self):
        requests = []
        provider = OpenAIProvider(settings(), ALLOW, api_key=KEY)
        attach_sync(provider, lambda request: requests.append(request) or event_response(DELTA + terminal()))
        output = StringIO()
        with (patch("interview_copilot.rag.answer.OpenAIProvider", return_value=provider) as factory,
              patch("interview_copilot.rag.answer.retrieve_for_answer", return_value=AnswerRetrieval("bm25")) as retrieval,
              redirect_stdout(output)):
            with self.assertRaises(CloudPermissionError):
                run_answer("What is a hash map?", profile="mobile", strategy=None, top_k=3,
                           budget=500, no_rag=True, settings=settings())
            factory.assert_not_called()
            retrieval.assert_not_called()
            self.assertEqual(run_answer("What is a hash map?", profile="mobile", strategy=None, top_k=3,
                                        budget=500, no_rag=False, settings=settings(), sharing=ALLOW,
                                        candidate_path=Path("candidate-not-authorized.toml")), 0)
            retrieval.assert_called_once()
        self.assertEqual(len(requests), 1)
        body = json.loads(requests[0].content)
        self.assertIn("hash map", repr(body["input"]))
        self.assertNotIn("<retrieved_evidence>", repr(body["input"]))
        self.assertNotIn("<professional_context>", body["input"][1]["content"])
        self.assertIn("estimated cost=", output.getvalue())
        self.assertNotIn(KEY, output.getvalue())
