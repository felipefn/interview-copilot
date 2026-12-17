import asyncio
import json
import os
import unittest
from contextlib import aclosing, closing
from dataclasses import replace
from unittest.mock import patch

import anthropic
import httpx2

from interview_copilot.config import Settings
from interview_copilot.llm.anthropic_provider import AnthropicError, AnthropicProvider
from interview_copilot.llm.cloud import CloudPermissionError, CloudSharing, cloud_provider
from interview_copilot.llm.provider import ContentDelta, GenerationCompleted, GenerationOptions, GenerationRequest, ReasoningMode
from interview_copilot.llm.streaming import StreamMetrics

KEY = "test-key-not-a-credential"
ALLOW = CloudSharing(authorized=True, question=True)
MESSAGES = ({"role": "system", "content": "Answer the question."},
            {"role": "user", "content": "How does a hash map work?"})


def settings(**overrides):
    defaults = Settings("http://127.0.0.1:1234/v1", "claude-sonnet-5-5", "lm-studio", 0.4, 1024, 5, 10, 4, True,
                        generation_provider="anthropic", openai_max_calls=3)
    return replace(defaults, **overrides)


def sse(kind, **fields):
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **fields})}\n\n".encode()


def stream(model="claude-sonnet-5-5", stop="end_turn", text="Hash maps"):
    message = {"id": "msg_test", "type": "message", "role": "assistant", "model": model, "content": [],
               "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 1}}
    return (sse("message_start", message=message)
            + sse("content_block_start", index=0, content_block={"type": "text", "text": ""})
            + sse("content_block_delta", index=0, delta={"type": "text_delta", "text": text})
            + sse("content_block_stop", index=0)
            + sse("message_delta", delta={"stop_reason": stop, "stop_sequence": None}, usage={"output_tokens": 100})
            + sse("message_stop"))


def ok(payload):
    return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=payload)


def attach(provider, handler):
    transport = httpx2.MockTransport(handler)
    provider.__dict__["_sync"] = anthropic.Anthropic(api_key=KEY, max_retries=0, http_client=httpx2.Client(transport=transport))
    provider.__dict__["_async"] = anthropic.AsyncAnthropic(api_key=KEY, max_retries=0,
                                                           http_client=httpx2.AsyncClient(transport=transport))


def request(reasoning=ReasoningMode.OFF):
    return GenerationRequest(MESSAGES, GenerationOptions(max_output_tokens=1024, reasoning=reasoning))


class AnthropicProviderTests(unittest.TestCase):
    def test_streams_text_and_reports_usage_cost_and_a_fast_request(self):
        sent = []

        def send(http):
            sent.append(http)
            return ok(stream())

        metrics = StreamMetrics()
        with closing(AnthropicProvider(settings(), ALLOW, api_key=KEY)) as provider:
            attach(provider, send)
            events = list(provider.generate(request(), metrics))
        self.assertEqual(events[0], ContentDelta("Hash maps"))
        self.assertIsInstance(events[-1], GenerationCompleted)
        body = json.loads(sent[0].content)
        self.assertEqual(body["system"], "Answer the question.")
        self.assertEqual(body["messages"], [{"role": "user", "content": "How does a hash map work?"}])
        self.assertEqual(body["thinking"], {"type": "between_tools"})
        self.assertEqual(body["output_config"], {"effort": "low"})
        self.assertNotIn("fallbacks", body)
        self.assertEqual(metrics.cloud.input_tokens, 1000)
        self.assertEqual(metrics.cloud.output_tokens, 100)
        self.assertAlmostEqual(metrics.cloud.estimated_cost_usd, (1000 * 2 + 100 * 10) / 1_000_000)

    def test_models_that_keep_reasoning_use_the_default_refusal_fallback(self):
        sent = []

        def send(http):
            sent.append(http)
            return ok(stream("claude-opus-5-5"))

        with closing(AnthropicProvider(settings(model="claude-opus-5-5"), ALLOW, api_key=KEY)) as provider:
            attach(provider, send)
            list(provider.generate(request()))
        body = json.loads(sent[0].content)
        self.assertEqual(body["fallbacks"], "default")
        self.assertNotIn("thinking", body)
        self.assertIn("server-side-fallback-2026-07-01", sent[0].headers["anthropic-beta"])

    def test_haiku_disables_thinking(self):
        sent = []
        with closing(AnthropicProvider(settings(model="claude-haiku-5-5"), ALLOW, api_key=KEY)) as provider:
            attach(provider, lambda http: sent.append(http) or ok(stream("claude-haiku-5-5")))
            list(provider.generate(request()))
        self.assertEqual(json.loads(sent[0].content)["thinking"], {"type": "disabled"})

    def test_stop_reasons_and_api_errors_map_to_safe_codes(self):
        cases = {
            "anthropic_filtered": lambda _: ok(stream(stop="refusal")),
            "anthropic_output_limit": lambda _: ok(stream(stop="max_tokens")),
            "anthropic_quota_exhausted": lambda _: httpx2.Response(400, json={"type": "error", "error": {
                "type": "invalid_request_error", "message": "Your credit balance is too low to access the Claude API."}}),
            "anthropic_authentication_failed": lambda _: httpx2.Response(401, json={"type": "error", "error": {
                "type": "authentication_error", "message": "invalid x-api-key"}}),
            "anthropic_model_unavailable": lambda _: httpx2.Response(404, json={"type": "error", "error": {
                "type": "not_found_error", "message": "model"}}),
            "anthropic_rate_limited": lambda _: httpx2.Response(429, json={"type": "error", "error": {
                "type": "rate_limit_error", "message": "slow down"}}),
        }
        for code, handler in cases.items():
            with self.subTest(code), closing(AnthropicProvider(settings(), ALLOW, api_key=KEY)) as provider:
                attach(provider, handler)
                with self.assertRaises(AnthropicError) as raised:
                    list(provider.generate(request()))
                self.assertEqual(raised.exception.code, code)
                self.assertNotIn(KEY, raised.exception.message)

    def test_consent_and_call_limit_are_checked_before_dispatch(self):
        for consent in (CloudSharing(), CloudSharing(authorized=True)):
            provider = AnthropicProvider(settings(), consent, api_key=KEY)
            attach(provider, lambda _: self.fail("Dispatch without consent"))
            with self.assertRaises(CloudPermissionError):
                list(provider.generate(request()))
        with closing(AnthropicProvider(settings(openai_max_calls=1), ALLOW, api_key=KEY)) as provider:
            attach(provider, lambda _: ok(stream()))
            list(provider.generate(request()))
            with self.assertRaises(AnthropicError) as raised:
                list(provider.generate(request()))
            self.assertEqual(raised.exception.code, "anthropic_call_limit")

    def test_missing_credentials_are_reported_without_a_request(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "ANTHROPIC_PROFILE": "", "HOME": "/nonexistent"}):
            os.environ.pop("ANTHROPIC_API_KEY"); os.environ.pop("ANTHROPIC_PROFILE")
            with closing(AnthropicProvider(settings(), ALLOW)) as provider:
                self.assertEqual(provider.availability().error.code, "anthropic_credential_missing")

    def test_async_stream_completes(self):
        async def run():
            async with aclosing(AnthropicProvider(settings(), ALLOW, api_key=KEY)) as provider:
                attach(provider, lambda _: ok(stream()))
                return [event async for event in provider.agenerate(request())]

        events = asyncio.run(run())
        self.assertEqual(events[0], ContentDelta("Hash maps"))
        self.assertIsInstance(events[-1], GenerationCompleted)

    def test_settings_and_factory_select_claude(self):
        with patch.dict(os.environ, {"IC_GENERATION_PROVIDER": "anthropic"}, clear=False):
            os.environ.pop("IC_GENERATION_MODEL", None)
            configured = Settings.from_env()
        self.assertTrue(configured.uses_cloud)
        self.assertEqual(configured.model, "claude-sonnet-5-5")
        self.assertEqual(configured.generation_base_url, "https://api.anthropic.com")
        self.assertIsInstance(cloud_provider(configured, ALLOW), AnthropicProvider)


if __name__ == "__main__":
    unittest.main()
