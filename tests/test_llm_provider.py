import asyncio
import json
import unittest
from contextlib import aclosing, closing
from dataclasses import replace
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx2

from interview_copilot.config import Settings
from interview_copilot.llm import GenerationProvider, LMStudioProvider
from interview_copilot.llm.errors import LLMConnectionError, LLMError, LLMResponseError, LLMStreamInterruptedError
from interview_copilot.llm.metrics import StreamMetrics
from interview_copilot.llm.provider import (
    AvailabilityStatus,
    ContentDelta,
    ExecutionLocation,
    GenerationCompleted,
    GenerationOptions,
    GenerationRequest,
    Metric,
    MetricSource,
    ModelIdentity,
    ProviderCapabilities,
    ReasoningMode,
    TokenUsage,
    astream_text,
    stream_text,
)
from interview_copilot.rag.embeddings import EmbeddingConfiguration
from interview_copilot.rag.inspection import GenerationInspection
from interview_copilot.rag.token_count import _loaded_instance


SETTINGS = Settings("http://127.0.0.1:1234/v1", "fixture", "fixture-token", 0.4, 192, 5, 120, 0, False)
MESSAGES = ({"role": "system", "content": "Answer using the supplied context."},
            {"role": "user", "content": "Question and fixture context."})


def frame(payload):
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return f"data: {data}\n\n".encode()


def request(provider: GenerationProvider):
    return GenerationRequest(MESSAGES, provider.options)


class ProviderTests(unittest.TestCase):
    def test_native_content_completion_and_request_overrides(self):
        with closing(LMStudioProvider(SETTINGS, context_window=8192)) as provider:
            def reply(http_request):
                self.assertEqual(http_request.url.path, "/api/v1/chat")
                self.assertEqual(json.loads(http_request.content), {
                    "model": "fixture", "stream": True, "temperature": 0.2, "max_output_tokens": 48,
                    "reasoning": "off", "system_prompt": MESSAGES[0]["content"],
                    "input": MESSAGES[1]["content"], "store": False,
                })
                return httpx2.Response(200, content=b"".join(map(frame, (
                    {"type": "chat.start", "model_instance_id": "loaded-fixture"},
                    {"type": "model_load.end", "load_time_seconds": 0.04},
                    {"type": "reasoning.delta", "content": "private reasoning"},
                    {"type": "message.delta", "content": "First "},
                    {"type": "message.delta", "content": "answer."},
                    {"type": "chat.end", "result": {"stats": {
                        "input_tokens": 12, "total_output_tokens": 3, "reasoning_output_tokens": 0,
                        "time_to_first_token_seconds": 0.125,
                    }}},
                ))))

            provider._http = httpx2.Client(transport=httpx2.MockTransport(reply), **provider._http_options())
            generation = GenerationRequest(MESSAGES, GenerationOptions(0.2, 48, ReasoningMode.OFF))
            first, second, complete = list(provider.generate(generation))
            self.assertEqual((first, second), (ContentDelta("First "), ContentDelta("answer.")))
            self.assertIsInstance(complete, GenerationCompleted)
            self.assertEqual(complete.model, ModelIdentity("lm-studio", "fixture"))
            self.assertEqual(complete.reported_model, "loaded-fixture")
            self.assertEqual(complete.usage.input, Metric(12, MetricSource.MEASURED))
            self.assertEqual(complete.usage.output, Metric(3, MetricSource.MEASURED))
            self.assertEqual(complete.usage.reasoning, Metric(0, MetricSource.MEASURED))
            self.assertEqual(complete.inference.time_to_first_token_ms, Metric(125.0, MetricSource.MEASURED))
            self.assertEqual(complete.inference.model_load_seconds, Metric(0.04, MetricSource.MEASURED))
            self.assertEqual(provider.capabilities.execution, ExecutionLocation.LOCAL)
            self.assertEqual(provider.capabilities.context_window, 8192)
            self.assertIsNone(provider.capabilities.output_limit)
            self.assertTrue(provider.capabilities.inference_metrics)

    def test_model_catalog_probe_distinguishes_absence_from_failure(self):
        with closing(LMStudioProvider(SETTINGS)) as provider:
            probe = Mock()
            provider._client = probe
            probe.models.list.return_value = SimpleNamespace(data=[SimpleNamespace(id="fixture")])
            self.assertEqual(provider.availability().status, AvailabilityStatus.AVAILABLE)
            self.assertEqual(provider.check_model(), (True, "model 'fixture' is loaded and ready"))
            probe.models.list.return_value = SimpleNamespace(data=[])
            self.assertEqual(provider.availability().status, AvailabilityStatus.MODEL_UNAVAILABLE)
            probe.models.list.side_effect = ValueError("private upstream body")
            failure = provider.availability()
            self.assertEqual(failure.status, AvailabilityStatus.PROBE_FAILED)
            self.assertIsInstance(failure.error, LLMResponseError)
            self.assertNotIn("private upstream body", failure.detail)
            self.assertEqual({call[0] for call in probe.method_calls}, {"models.list"})

    def test_generation_tokenizer_and_embeddings_use_their_own_addresses(self):
        settings = replace(SETTINGS, generation_endpoint="http://127.0.0.1:4321/api/v1")
        with closing(LMStudioProvider(settings)) as provider:
            def reply(http_request):
                self.assertEqual(str(http_request.url), "http://127.0.0.1:4321/api/v1/chat")
                return httpx2.Response(200, content=frame({"type": "chat.end"}))

            provider._http = httpx2.Client(transport=httpx2.MockTransport(reply), **provider._http_options())
            complete, = list(provider.generate(request(provider)))
            self.assertEqual(complete.usage, TokenUsage())
            self.assertEqual(str(provider._client.base_url), "http://127.0.0.1:4321/v1/")
        catalog_url = "http://127.0.0.1:4321/api/v1/models"
        response = httpx2.Response(200, request=httpx2.Request("GET", catalog_url), json={"models": []})
        with patch("interview_copilot.rag.token_count.httpx2.get", return_value=response) as catalog:
            self.assertIsNone(_loaded_instance(settings))
        self.assertEqual(catalog.call_args.args[0], catalog_url)
        self.assertEqual(EmbeddingConfiguration.for_lm_studio(settings).endpoint, "http://127.0.0.1:1234/v1/embeddings")

    def test_interruption_yields_visible_content_without_fake_completion(self):
        for backend, data in (
            ("native", {"type": "message.delta", "content": "Partial"}),
            ("openai", {"choices": [{"delta": {"content": "Partial"}}]}),
        ):
            with self.subTest(backend=backend), closing(LMStudioProvider(replace(SETTINGS, backend=backend))) as provider:
                provider._http = httpx2.Client(
                    transport=httpx2.MockTransport(lambda _: httpx2.Response(200, content=frame(data))),
                    **provider._http_options(),
                )
                with closing(provider.generate(request(provider))) as stream:
                    self.assertEqual(next(stream), ContentDelta("Partial"))
                    with self.assertRaises(LLMStreamInterruptedError):
                        next(stream)

    def test_connection_errors_follow_common_hierarchy(self):
        with closing(LMStudioProvider(SETTINGS)) as provider:
            def fail(http_request):
                raise httpx2.ConnectError("private upstream body", request=http_request)

            provider._http = httpx2.Client(transport=httpx2.MockTransport(fail), **provider._http_options())
            with self.assertRaises(LLMConnectionError) as raised:
                list(provider.generate(request(provider)))
            self.assertNotIn("private upstream body", str(raised.exception))

    def test_text_bridge_preserves_estimate_provenance(self):
        model = ModelIdentity("fixture-provider", "fixture")
        complete = GenerationCompleted(model, usage=TokenUsage(input=Metric(42, MetricSource.ESTIMATED)))
        capabilities = ProviderCapabilities(ExecutionLocation.LOCAL, streaming=True, cancellation=False)
        provider = Mock(options=GenerationOptions(), capabilities=capabilities)
        provider.generate.return_value = (event for event in (ContentDelta("Visible"), complete))
        metrics = StreamMetrics()
        self.assertEqual(list(stream_text(provider, MESSAGES, metrics)), ["Visible"])
        inspector = GenerationInspection("fixture", "q1", "g1", {}, "mobile", "natural", "fixture-token")
        inspector.record_stream(metrics, started=metrics.started_at, first_visible=None, final_ms=None, ended=perf_counter())
        self.assertEqual(inspector.model["provider"], model.provider_id)
        self.assertEqual(inspector.usage["input"], {"tokens": 42, "quality": "estimated"})
        self.assertEqual(inspector.usage["output"], {"tokens": None, "quality": "unavailable"})


class AsyncProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_application_refuses_remote_provider_before_dispatching_messages(self):
        capabilities = ProviderCapabilities(ExecutionLocation.REMOTE, streaming=True, cancellation=True)
        provider = Mock(capabilities=capabilities)
        messages = [{"role": "user", "content": "Fictional professional data and previous interview turns."}]
        with self.assertRaisesRegex(LLMError, "local provider"):
            list(stream_text(provider, messages))
        with self.assertRaisesRegex(LLMError, "local provider"):
            await anext(astream_text(provider, messages))
        provider.generate.assert_not_called()
        provider.agenerate.assert_not_called()

    async def test_compatible_completion_waits_for_usage_and_done(self):
        settings = replace(SETTINGS, base_url="https://fixture.invalid/v1", backend="openai", disable_thinking=True)
        async with aclosing(LMStudioProvider(settings)) as provider:
            def reply(http_request):
                self.assertEqual(http_request.url.path, "/v1/chat/completions")
                body = json.loads(http_request.content)
                self.assertEqual(body["messages"], list(MESSAGES))
                self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
                return httpx2.Response(200, content=b"".join(map(frame, (
                    {"model": "loaded-fixture", "choices": [{"delta": {"reasoning_content": "private reasoning"}}]},
                    {"choices": [{"delta": {"content": "Visible"}, "finish_reason": "stop"}]},
                    {"usage": {"prompt_tokens": 21, "completion_tokens": 4}, "choices": []},
                    "[DONE]",
                ))))

            provider._async_http = httpx2.AsyncClient(transport=httpx2.MockTransport(reply), **provider._http_options())
            first, complete = [event async for event in provider.agenerate(request(provider))]
            self.assertEqual(first, ContentDelta("Visible"))
            self.assertEqual(complete.usage.input, Metric(21, MetricSource.MEASURED))
            self.assertEqual(complete.usage.reasoning, Metric())
            self.assertEqual(complete.inference.time_to_first_token_ms, Metric())
            self.assertEqual(provider.capabilities.execution, ExecutionLocation.REMOTE)
            self.assertFalse(provider.capabilities.tokenizer)
            self.assertFalse(provider.capabilities.inference_metrics)

    async def test_cancelled_text_consumer_closes_active_http_response(self):
        waiting = asyncio.Event()
        closed = asyncio.Event()

        class PendingAnswer(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield frame({"type": "message.delta", "content": "Partial"})
                waiting.set()
                await asyncio.Future()

            async def aclose(self):
                closed.set()

        async with aclosing(LMStudioProvider(SETTINGS)) as provider:
            provider._async_http = httpx2.AsyncClient(
                transport=httpx2.MockTransport(lambda _: httpx2.Response(200, stream=PendingAnswer())),
                **provider._http_options(),
            )
            metrics = StreamMetrics()
            pieces = []

            async def consume():
                async with aclosing(provider.astream_messages(MESSAGES, metrics)) as stream:
                    async for piece in stream:
                        pieces.append(piece)

            consumer = asyncio.create_task(consume())
            try:
                await asyncio.wait_for(waiting.wait(), timeout=2)
            finally:
                consumer.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await consumer
            self.assertEqual(pieces, ["Partial"])
            self.assertTrue(closed.is_set())
            self.assertIsNone(metrics.completion)
