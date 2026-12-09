import asyncio
import json
import os
import signal
import unittest
from contextlib import redirect_stdout, suppress
from io import StringIO
from unittest.mock import patch

import httpx2

from interview_copilot.config import Settings
from interview_copilot.conversation import ConversationContextManager
from interview_copilot.live import GenerationTrigger, LiveTerminal, run_live_session
from interview_copilot.llm.client import LLMClient, LLMError
from interview_copilot.llm.streaming import StreamMetrics
from interview_copilot.transcription.source import TranscriptionEvent


class RecordedTerminal(LiveTerminal):
    def __init__(self):
        super().__init__()
        self.lines = []
        self.pieces = []
        self.timed = asyncio.Event()

    def line(self, message):
        self.lines.append(message)
        if message.startswith("[timing]"):
            self.timed.set()

    def piece(self, text):
        self.pieces.append(text)


class GenerationTriggerTests(unittest.IsolatedAsyncioTestCase):
    async def test_enter_uses_snapshot_and_rejects_concurrent_requests(self):
        context = ConversationContextManager()
        terminal = RecordedTerminal()
        received = asyncio.Queue()
        resume = asyncio.Event()

        async def stream(transcript, _metrics):
            received.put_nowait(transcript)
            yield "I would "
            await resume.wait()
            yield "start with a plan."

        trigger = GenerationTrigger(context, stream, terminal)
        self.addAsyncCleanup(trigger.close)
        self.assertFalse(trigger.request())
        context.apply(TranscriptionEvent("final", "1", "We work in small teams.", 100))
        context.apply(TranscriptionEvent("partial", "2", "How do you plan your work?", 200))
        self.assertTrue(received.empty())
        self.assertTrue(trigger.request())
        self.assertFalse(trigger.request())
        context.apply(TranscriptionEvent("final", "2", "How do you plan your work on a team?", 200))

        async with asyncio.timeout(2):
            self.assertEqual(await received.get(), "[final] We work in small teams.\n[partial] How do you plan your work?")
            self.assertFalse(trigger.request())
            self.assertEqual(terminal.pieces, ["I would "])
            resume.set()
            await terminal.timed.wait()
            self.assertEqual(terminal.pieces, ["I would ", "start with a plan."])
            self.assertRegex(terminal.lines[-1], r"first token=\d+\.\d+s  total=\d+\.\d+s")
            self.assertTrue(trigger.request())
            self.assertIn("[final] How do you plan your work on a team?", await received.get())

    async def test_llm_failure_allows_another_attempt(self):
        context = ConversationContextManager()
        context.apply(TranscriptionEvent("final", "1", "Tell me about yourself.", 100))
        terminal = RecordedTerminal()
        attempted = asyncio.Queue()

        async def stream(_, _metrics):
            attempted.put_nowait(None)
            yield "A partial answer."
            raise LLMError("LM Studio unavailable", hint="Start the local server.")

        trigger = GenerationTrigger(context, stream, terminal)
        self.addAsyncCleanup(trigger.close)
        self.assertTrue(trigger.request())
        async with asyncio.timeout(2):
            await attempted.get()
            self.assertEqual(terminal.lines, ["[error] LM Studio unavailable", "[hint] Start the local server."])
            self.assertTrue(trigger.request())
            await attempted.get()


class LiveSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_capture_continues_during_streaming_and_ctrl_c_closes_both(self):
        class FakeSource:
            events_read = asyncio.Queue()
            pending_events = asyncio.Queue()
            closed = False
            stop_requested = False

            async def events(self):
                try:
                    while (event := await self.pending_events.get()) is not None:
                        yield event
                        self.events_read.put_nowait(event)
                finally:
                    self.closed = True

            def request_stop(self):
                self.stop_requested = True
                self.pending_events.put_nowait(TranscriptionEvent("final", "3", "Final pending audio.", 300))
                self.pending_events.put_nowait(None)

        source = FakeSource()
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def stream(transcript, _metrics):
            self.assertIn("What is your approach?", transcript)
            started.set()
            try:
                yield "I start by listening."
                await asyncio.Future()
            finally:
                cancelled.set()

        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        output = StringIO()
        loop = asyncio.get_running_loop()
        with redirect_stdout(output), patch.object(loop, "add_signal_handler") as signal_handler:
            task = asyncio.create_task(run_live_session(source, stream, read_fd))
            try:
                async with asyncio.timeout(2):
                    source.pending_events.put_nowait(TranscriptionEvent("partial", "1", "What is your approach?", 100))
                    await source.events_read.get()
                    self.assertFalse(started.is_set())
                    os.write(write_fd, b"\n")
                    await started.wait()
                    source.pending_events.put_nowait(TranscriptionEvent("final", "2", "Audio still arriving.", 200))
                    await source.events_read.get()
                    self.assertIn("[final] Audio still arriving.", output.getvalue())
                    signum, callback = signal_handler.call_args.args
                    self.assertEqual(signum, signal.SIGINT)
                    callback()
                    await task
            finally:
                if not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

        self.assertIn("[suggestion] I start by listening.", output.getvalue())
        self.assertIn("[final] Final pending audio.", output.getvalue())
        self.assertTrue(cancelled.is_set())
        self.assertTrue(source.stop_requested)
        self.assertTrue(source.closed)


class LiveLLMClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_existing_settings_and_streams_context_request(self):
        settings = Settings("http://127.0.0.1:1234/v1", "local-model", "lm-studio", 0.4, 1024, 5, 120, 0, True)
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            self.assertEqual(request.url.path, "/api/v1/chat")
            chunks = [
                {"type": "chat.start", "model_instance_id": "local-model"},
                {"type": "reasoning.delta", "content": "Private reasoning"},
                {"type": "message.delta", "content": "I would "},
                {"type": "message.delta", "content": "start small."},
                {"type": "chat.end"},
            ]
            body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
            return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=body)

        http = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        http.base_url = "http://127.0.0.1:1234/api/v1/"
        client = LLMClient(settings)
        self.addAsyncCleanup(client.aclose)
        metrics = StreamMetrics()
        with patch("interview_copilot.llm.client.httpx2.AsyncClient", return_value=http):
            transcript = "[final] First question?\n[partial] How do you set a goal?"
            pieces = [piece async for piece in client.stream_context_suggestion(transcript, metrics)]
        await client.aclose()

        self.assertEqual(pieces, ["I would ", "start small."])
        self.assertTrue(http.is_closed)
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request["model"], "local-model")
        self.assertTrue(request["stream"])
        self.assertEqual(request["input"], transcript)
        self.assertEqual(request["reasoning"], "off")
        self.assertEqual(request["max_output_tokens"], 1024)
        self.assertIn("most recent interview question", request["system_prompt"])
        self.assertIn("C1", request["system_prompt"])
        self.assertIn("Senior Software Engineer", request["system_prompt"])
        self.assertIn("100 to 180 words", request["system_prompt"])
        self.assertIn("60 to 100 words", request["system_prompt"])
        self.assertIn("Do NOT invent", request["system_prompt"])
        self.assertLessEqual(metrics.headers, metrics.sse)
        self.assertLessEqual(metrics.sse, metrics.reasoning)
        self.assertLessEqual(metrics.reasoning, metrics.visible)
        self.assertLessEqual(metrics.visible, metrics.total)
