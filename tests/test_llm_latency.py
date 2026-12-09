import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import httpx2

from interview_copilot.config import Settings
from interview_copilot.llm.benchmark import QUESTIONS, run_benchmark
from interview_copilot.llm.client import LLMClient, LLMError, LLMHttpError
from interview_copilot.llm.prompts import SYSTEM_PROMPT
from interview_copilot.llm.streaming import ChatStream, StreamMetrics


def sse(*events):
    return "".join(f"event: {event['type']}\r\ndata: {json.dumps(event)}\r\n\r\n" for event in events)


class ConfigTests(unittest.TestCase):
    def test_reads_project_configuration_and_preserves_env_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pyproject.toml"
            path.write_text('[tool.interview-copilot]\nmodel = "other"\ntemperature = 0.2\nmax_tokens = 120\n')
            with patch.dict(os.environ, {}, clear=True):
                settings = Settings.from_env(path)
                self.assertEqual((settings.model, settings.temperature, settings.max_tokens), ("other", 0.2, 120))
                self.assertEqual(Settings.from_env(path.with_name("missing.toml")).max_tokens, 192)
            with patch.dict(os.environ, {"IC_LMSTUDIO_MODEL": "override", "IC_MAX_TOKENS": "90"}, clear=True):
                settings = Settings.from_env(path)
                self.assertEqual((settings.model, settings.temperature, settings.max_tokens), ("override", 0.2, 90))


class StreamTimingTests(unittest.TestCase):
    def test_times_protocol_stages_and_filters_split_thinking_tags(self):
        metrics = StreamMetrics(started_at=10)
        stream = ChatStream(metrics)
        lines = sse(
            {"type": "chat.start", "model_instance_id": "instance"},
            {"type": "reasoning.delta", "content": "Hidden reasoning"},
            {"type": "message.delta", "content": "<thi"},
            {"type": "message.delta", "content": "nk>Inline reasoning</th"},
            {"type": "message.delta", "content": "ink>I would "},
            {"type": "message.delta", "content": "listen first."},
            {"type": "chat.end", "result": {"stats": {"reasoning_output_tokens": 9}}},
        ).splitlines()
        with patch("interview_copilot.llm.streaming.time.perf_counter", side_effect=[11, 12, 13, 16, 20]):
            metrics.mark("headers")
            visible = [text for line in lines if (text := stream.feed(line))]
        self.assertEqual(visible, ["I would ", "listen first."])
        self.assertEqual((metrics.headers, metrics.sse, metrics.reasoning, metrics.visible, metrics.total), (1, 2, 3, 6, 10))
        self.assertIn("reasoning tokens=9", metrics.summary())

    def test_reports_incomplete_stream_as_failure(self):
        settings = Settings("http://localhost:1234/v1", "model", "lm-studio", 0.4, 192, 5, 120, 0, False)
        client = LLMClient(settings)

        def respond(request):
            self.assertNotIn("reasoning", json.loads(request.content))
            return httpx2.Response(200, text=sse({"type": "message.delta", "content": "Some content"}))

        client._http = httpx2.Client(base_url="http://localhost:1234/api/v1/", transport=httpx2.MockTransport(respond))
        self.addCleanup(client.close)
        with self.assertRaisesRegex(LLMError, "before sending chat.end"):
            list(client.stream_suggestion("Question?"))


class NativeChatCompatibilityTests(unittest.TestCase):
    def setUp(self):
        settings = Settings("http://localhost:1234/v1", "model", "lm-studio", 0.2, 150, 5, 120, 0, True)
        self.client = LLMClient(settings)
        self.addCleanup(self.client.close)

    def test_sends_only_fields_supported_by_native_chat(self):
        def respond(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/v1/chat")
            self.assertEqual(json.loads(request.content), {
                "model": "model",
                "system_prompt": SYSTEM_PROMPT,
                "input": "Question?",
                "temperature": 0.2,
                "max_output_tokens": 150,
                "stream": True,
                "store": False,
                "reasoning": "off",
            })
            return httpx2.Response(200, text=sse({"type": "chat.end"}))

        with patch("interview_copilot.llm.client.httpx2.HTTPTransport", return_value=httpx2.MockTransport(respond)):
            self.assertEqual(list(self.client.stream_suggestion("Question?")), [])

    def test_http_400_hint_is_specific_to_reasoning(self):
        for detail, show_hint in (
            ("Unrecognized key(s) in object: 'ttl'", False),
            ({"message": "Temperature must be at most 1."}, False),
            ({"message": "This model does not support reasoning=off."}, True),
        ):
            with self.subTest(detail=detail):
                def respond(_request):
                    return httpx2.Response(400, json={"error": detail})

                with patch("interview_copilot.llm.client.httpx2.HTTPTransport", return_value=httpx2.MockTransport(respond)):
                    with self.assertRaises(LLMHttpError) as raised:
                        list(self.client.stream_suggestion("Question?"))
                    self.client.close()
                self.assertEqual(raised.exception.status_code, 400)
                self.assertEqual("IC_DISABLE_THINKING" in raised.exception.hint, show_hint)


class BenchmarkTests(unittest.TestCase):
    def test_loads_once_and_measures_five_generations_without_reasoning(self):
        settings = Settings("http://localhost:1234/v1", "model", "lm-studio", 0.2, 150, 5, 120, 0, True)
        client = LLMClient(settings)
        requests = []

        def respond(request):
            body = json.loads(request.content) if request.content else {}
            requests.append((request.url.path, body))
            if request.url.path == "/api/v1/models":
                return httpx2.Response(200, json={"models": [{"key": "model", "loaded_instances": []}]})
            if request.url.path == "/api/v1/models/load":
                return httpx2.Response(200, json={"instance_id": "model-warm"})
            return httpx2.Response(200, text=sse(
                {"type": "chat.start", "model_instance_id": "model-warm"},
                {"type": "message.delta", "content": "I would listen first."},
                {"type": "chat.end"},
            ))

        http = httpx2.Client(base_url="http://localhost:1234/api/v1/", transport=httpx2.MockTransport(respond))
        client._http = http
        output = StringIO()
        with (
            patch("interview_copilot.llm.benchmark.Settings.from_env", return_value=settings),
            patch("interview_copilot.llm.benchmark.LLMClient", return_value=client),
            redirect_stdout(output),
        ):
            self.assertEqual(run_benchmark([]), 0)
        self.assertTrue(http.is_closed)
        self.assertEqual([path for path, _ in requests], ["/api/v1/models", "/api/v1/models/load"] + ["/api/v1/chat"] * 5)
        self.assertEqual([body["input"] for _, body in requests[2:]], list(QUESTIONS))
        for _, body in requests[2:]:
            self.assertEqual(body["model"], "model-warm")
            self.assertEqual(body["reasoning"], "off")
            self.assertEqual(body["temperature"], 0.2)
            self.assertEqual(body["max_output_tokens"], 150)
            self.assertFalse(body["store"])
        self.assertEqual(output.getvalue().count("[timing]"), 5)
        self.assertIn("reasoning=n/a (0/5)", output.getvalue())
        self.assertIn("[median]", output.getvalue())
