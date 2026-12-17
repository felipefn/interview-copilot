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
from interview_copilot.llm.benchmark import QUESTIONS, TECHNICAL_QUESTIONS, run_benchmark
from interview_copilot.llm.client import LLMClient, LLMError, LLMHttpError
from interview_copilot.llm.prompts import SYSTEM_PROMPT
from interview_copilot.llm.streaming import ChatStream, StreamMetrics


def sse(*events):
    return "".join(f"event: {event['type']}\r\ndata: {json.dumps(event)}\r\n\r\n" for event in events)


def openai_sse(*chunks):
    return "".join(f"data: {json.dumps(chunk)}\r\n\r\n" for chunk in chunks) + "data: [DONE]\r\n\r\n"


class ConfigTests(unittest.TestCase):
    def test_reads_project_configuration_and_preserves_env_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pyproject.toml"
            path.write_text('[tool.interview-copilot]\nmodel = "other"\ntemperature = 0.2\nmax_tokens = 120\n')
            with patch.dict(os.environ, {}, clear=True):
                settings = Settings.from_env(path)
                self.assertEqual((settings.model, settings.temperature, settings.max_tokens), ("other", 0.2, 120))
                self.assertEqual(settings.backend, "native")
                self.assertEqual(Settings.from_env(path.with_name("missing.toml")).max_tokens, 384)
            with patch.dict(os.environ, {"IC_LMSTUDIO_MODEL": "override", "IC_MAX_TOKENS": "90"}, clear=True):
                settings = Settings.from_env(path)
                self.assertEqual((settings.model, settings.temperature, settings.max_tokens), ("override", 0.2, 90))

    def test_selects_openai_backend_from_environment(self):
        with patch.dict(os.environ, {"IC_LMSTUDIO_BACKEND": "openai"}, clear=True):
            settings = Settings.from_env()
            self.assertEqual(settings.backend, "openai")
            self.assertEqual(settings.generation_provider, "lm-studio")
            self.assertEqual(settings.generation_base_url, settings.base_url)

    def test_selects_generation_route_without_changing_embeddings(self):
        variables = {
            "IC_GENERATION_PROVIDER": "lm-studio",
            "IC_GENERATION_MODEL": "generation-model",
            "IC_GENERATION_BASE_URL": "http://127.0.0.1:2345/api/v1",
            "IC_LMSTUDIO_BACKEND": "openai",
            "IC_LMSTUDIO_MODEL": "old-model",
            "IC_LMSTUDIO_BASE_URL": "http://127.0.0.1:3456/v1",
            "IC_EMBEDDING_MODEL": "embedding-model",
        }
        with patch.dict(os.environ, variables, clear=True):
            settings = Settings.from_env()
        self.assertEqual(settings.model, "generation-model")
        self.assertEqual(settings.generation_base_url, variables["IC_GENERATION_BASE_URL"])
        self.assertEqual(settings.base_url, variables["IC_LMSTUDIO_BASE_URL"])
        self.assertEqual(settings.embedding_model, "embedding-model")
        with patch.dict(os.environ, {"IC_GENERATION_PROVIDER": "unregistered"}, clear=True):
            with self.assertRaisesRegex(ValueError, "IC_GENERATION_PROVIDER"):
                Settings.from_env()

    def test_project_uses_384_tokens_by_default(self):
        path = Path(__file__).resolve().parents[1] / "pyproject.toml"
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(Settings.from_env(path).max_tokens, 384)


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
        with patch("interview_copilot.llm.metrics.time.perf_counter", side_effect=[11, 12, 13, 16, 20]):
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


class OpenAIChatCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    def test_uses_loaded_lm_studio_instance_and_sends_qwen_template_option(self):
        settings = Settings("http://localhost:1234/v1", "qwen3.5-9b-mlx", "lm-studio", 0.4, 192, 5, 120, 0, True, "openai")
        client = LLMClient(settings)
        self.addCleanup(client.close)
        paths = []

        def respond(request):
            paths.append(request.url.path)
            if request.url.path == "/api/v1/models":
                return httpx2.Response(200, json={"models": [{"key": settings.model, "loaded_instances": [{"id": "warm"}]}]})
            self.assertEqual(request.method, "POST")
            self.assertEqual(json.loads(request.content), {
                "model": "warm",
                "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "Question?"}],
                "temperature": 0.4,
                "max_tokens": 192,
                "stream": True,
                "stream_options": {"include_usage": True},
                "chat_template_kwargs": {"enable_thinking": False},
            })
            return httpx2.Response(200, text=openai_sse(
                {"model": "warm", "choices": [{"delta": {"role": "assistant"}}]},
                {"choices": [{"delta": {"reasoning_content": "Private reasoning"}}]},
                {"choices": [{"delta": {"content": "I would listen first."}}]},
                {"choices": [], "usage": {"completion_tokens_details": {"reasoning_tokens": 3}}},
            ))

        stats = StreamMetrics()
        with patch("interview_copilot.llm.client.httpx2.HTTPTransport", return_value=httpx2.MockTransport(respond)):
            self.assertEqual(client.warm_model(), "warm")
            self.assertEqual(list(client.stream_suggestion("Question?", stats)), ["I would listen first."])
        self.assertEqual(paths, ["/api/v1/models", "/v1/chat/completions"])
        self.assertEqual(stats.model_instance, "warm")
        self.assertEqual(stats.reasoning_tokens, 3)
        self.assertLessEqual(stats.headers, stats.sse)
        self.assertLessEqual(stats.sse, stats.reasoning)
        self.assertLessEqual(stats.reasoning, stats.visible)
        self.assertLessEqual(stats.visible, stats.total)

    async def test_async_stream_can_leave_thinking_to_the_model_configuration(self):
        settings = Settings("http://localhost:1234/api/v1/", "qwen3.5-9b-mlx", "lm-studio", 0.4, 192, 5, 120, 0, False, "openai")
        client = LLMClient(settings)
        self.addAsyncCleanup(client.aclose)

        def respond(request):
            self.assertEqual(request.url.path, "/v1/chat/completions")
            body = json.loads(request.content)
            self.assertNotIn("chat_template_kwargs", body)
            self.assertNotIn("reasoning", body)
            return httpx2.Response(200, text=openai_sse(
                {"choices": [{"delta": {"content": "I would listen first."}}]},
                {"choices": [], "usage": {"completion_tokens_details": {"reasoning_tokens": 0}}},
            ))

        stats = StreamMetrics()
        with patch("interview_copilot.llm.client.httpx2.AsyncHTTPTransport", return_value=httpx2.MockTransport(respond)):
            pieces = [piece async for piece in client.stream_context_suggestion("Question?", stats)]
        self.assertEqual(pieces, ["I would listen first."])
        self.assertIsNone(stats.reasoning)
        self.assertEqual(stats.reasoning_tokens, 0)
        self.assertLessEqual(stats.visible, stats.total)


class BenchmarkTests(unittest.TestCase):
    def test_loads_once_and_measures_five_generations_without_reasoning(self):
        self._check_run([], QUESTIONS)

    def test_technical_benchmark_runs_the_five_flutter_and_git_questions(self):
        self._check_run(["--technical"], TECHNICAL_QUESTIONS)

    def _check_run(self, args, expected_questions):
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
            self.assertEqual(run_benchmark(args), 0)
        self.assertTrue(http.is_closed)
        self.assertEqual([path for path, _ in requests], ["/api/v1/models", "/api/v1/models/load"] + ["/api/v1/chat"] * 5)
        self.assertEqual([body["input"] for _, body in requests[2:]], list(expected_questions))
        for _, body in requests[2:]:
            self.assertEqual(body["model"], "model-warm")
            self.assertEqual(body["reasoning"], "off")
            self.assertEqual(body["temperature"], 0.2)
            self.assertEqual(body["max_output_tokens"], 150)
            self.assertFalse(body["store"])
        self.assertEqual(output.getvalue().count("[timing]"), 5)
        self.assertIn("reasoning=n/a (0/5)", output.getvalue())
        self.assertIn("[median]", output.getvalue())
