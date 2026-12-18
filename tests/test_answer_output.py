import asyncio
import io
import json
import tempfile
import unittest
from contextlib import chdir, nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx2

from interview_copilot.adaptive_question import AnswerStyle
from interview_copilot.config import Settings
from interview_copilot.llm.client import LLMClient, LLMOutputFormatError, LLMStreamInterruptedError
from interview_copilot.main import run as run_terminal
from interview_copilot.rag.answer import run_answer
from interview_copilot.rag.answer_output import AnswerOutput
from interview_copilot.rag.inspection import GenerationInspection
from interview_copilot.rag.live_answer import LiveAnswerSession, stream_live_answer
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "How does a database index work?"
SECRET = "SYNTHETIC_ANSWER_OUTPUT_API_KEY"
SETTINGS = Settings("http://127.0.0.1:1234/v1", "fixture", SECRET, 0, 384, 5, 120, 0, False)
RUNTIME = TokenRuntime(EstimatedTokenCounter(), 8192, SETTINGS.model)


def replay(text, question=QUESTION):
    output = AnswerOutput(question)
    deltas = [output.feed(char) for char in text]
    tail, _ = output.finish()
    return "".join(deltas) + tail, output.format_change


class OutputFormatTests(unittest.TestCase):
    def test_spoken_backticks_are_filtered_across_deltas_and_after_unwrapping(self):
        value = "Use `MethodChannel` and keep invokeMethod unchanged."
        expected = "Use MethodChannel and keep invokeMethod unchanged."
        for raw in (value, "```json\n" + json.dumps({"answer": value}) + "\n```"):
            for cut in range(1, len(raw)):
                with self.subTest(raw=raw, cut=cut):
                    output = AnswerOutput(QUESTION, spoken=True)
                    visible = output.feed(raw[:cut]) + output.feed(raw[cut:]) + output.finish()[0]
                    self.assertEqual(visible, expected)

    def test_conventional_deltas_are_incremental_and_preserve_markdown(self):
        for first in ("Start at the root.", "- **Open** the index.", 'Use {"name":"demo"} here.', "    if (ok) {"):
            with self.subTest(first=first):
                output = AnswerOutput(QUESTION)
                self.assertEqual(output.feed(first), first)
                self.assertEqual(output.feed('\nSecond line with a "quote".'), '\nSecond line with a "quote".')
                self.assertEqual(output.finish(), ("", ()))
                self.assertIsNone(output.format_change)

    def test_wrapper_is_hidden_until_validated_at_every_delta_boundary(self):
        value = '  - First "line"\n- second with \\ and {code}\nEmoji \U0001f680\t  '
        document = json.dumps({"answer": value})
        wrappers = (
            " \n" + document + "\r\n",
            "  ```JSON\r\n" + document + "\r\n```\n",
            "~~~json\n\n " + document + " \n\n  ~~~\n",
        )
        for raw in wrappers:
            for cut in range(1, len(raw)):
                with self.subTest(raw=raw, cut=cut):
                    output = AnswerOutput(QUESTION)
                    self.assertEqual(output.feed(raw[:cut]), "")
                    self.assertEqual(output.feed(raw[cut:]), "")
                    self.assertEqual(output.finish(), (value, ()))
            self.assertEqual(replay(raw)[0], value)

    def test_preserves_structured_examples_and_ordinary_json_documents(self):
        raw = '{"answer":"example"}'
        for question in ("Show a JSON example.", "Return the payload.", "How would you format the config as JSON?",
                         "Give me an example of a JSON object."):
            with self.subTest(question=question):
                self.assertEqual(replay(raw, question), (raw, None))
        for text in ('{"key":"example"}', '[{"answer":"example"}]', '{"answer":42}',
                     '{"answer":"ok","status":200}', 'HTTP/1.1 200 OK\n\n' + raw, raw + "\nThen explain.",
                     '```python\nreturn {"answer": "example"}\n```', '```json\n{"name":"example"}\n```'):
            with self.subTest(text=text):
                self.assertEqual(replay(text), (text, None))
        self.assertEqual(replay(raw, "How would you write a validator for JSON?"), ("example", "json_answer_unwrapped"))

    def test_malformed_wrapper_is_suppressed_without_partial_decoding(self):
        for raw in ('{"answer":"half', '{"answer" "missing colon"}', '{"answer":"bad\\q"}',
                    '{"answer":"bad unicode \\uD800"}', '```json\n{"answer":"no closing fence"}', '{"answ',
                    '{"answer":"one","answer":"two"}', '{"answer":"   "}'):
            with self.subTest(raw=raw):
                output = AnswerOutput(QUESTION)
                self.assertTrue(all(not output.feed(ch) for ch in raw))
                with self.assertRaises(LLMOutputFormatError):
                    output.finish()
                self.assertIn("suppressed", output.format_change)

    def test_candidate_limit_does_not_limit_disambiguated_prose(self):
        output = AnswerOutput(QUESTION)
        with self.assertRaises(LLMOutputFormatError):
            output.feed('{"answer":"' + "x" * 65536)
        self.assertEqual(output.format_change, "json_answer_wrapper_limit_exceeded")
        output = AnswerOutput(QUESTION)
        with self.assertRaises(LLMOutputFormatError):
            output.feed(" " * 1025)
        self.assertEqual(output.format_change, "ambiguous_output_prefix_limit_exceeded")
        plain = "Text " * 20000
        output = AnswerOutput(QUESTION)
        self.assertEqual(output.feed(plain), plain)

    def test_citation_suffix_is_separate_from_literal_content(self):
        text = 'Use {"literal":"<citations>"} in this example.'
        output = AnswerOutput(QUESTION, ("E1",))
        self.assertEqual(output.feed(json.dumps({"answer": text}) + "<citations>E1,E2</citations>"), "")
        self.assertEqual(output.finish(), (text, ("E1",)))
        self.assertTrue(output.citation_removed)
        raw_json = '{"answer":"<citations>literal</citations>"}'
        output = AnswerOutput("Show a JSON response.", ("E1",))
        rendered = [output.feed(char) for char in raw_json + "\n<citations>E1</citations>"]
        tail, cited = output.finish()
        self.assertEqual("".join(rendered) + tail, raw_json + "\n")
        self.assertEqual(cited, ("E1",))


def sse(deltas, *, complete=True):
    events = [{"type": "message.delta", "content": piece} for piece in deltas]
    if complete:
        events.append({"type": "chat.end", "result": {"stats": {"input_tokens": 10}}})
    return httpx2.Response(200, headers={"Content-Type": "text/event-stream"},
                           content="".join(f"data: {json.dumps(item)}\n\n" for item in events).encode())


def prepared(style=AnswerStyle.NATURAL):
    session = LiveAnswerSession(SETTINGS, load_profiles(ROOT / "knowledge")["mobile"], RUNTIME, None, style=style)
    return session.prepare((TranscriptionEvent("final", "one", QUESTION, 0),))


def inspect():
    return GenerationInspection("test-session", "test-q", "test-generation", {}, "mobile", "natural", SECRET)


class OutputPipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_spoken_style_removes_backticks_from_live_model_output(self):
        value = "Use `MethodChannel` to call the host."

        class FixtureClient:
            async def astream_messages(self, messages, metrics):
                for piece in ("Use ", "`", "MethodChannel", "` to call the host."):
                    yield piece

        for style in AnswerStyle:
            with self.subTest(style=style):
                pieces = [piece async for piece in stream_live_answer(prepared(style), FixtureClient(), 0, None)]
                self.assertEqual("".join(pieces), value.replace("`", "") if style is AnswerStyle.NATURAL else value)

    async def test_native_sse_cli_and_live_publish_identical_text_and_inspection(self):
        value = '  Start here.\n\n- **Preserve** "quotes" and {braces}.  '
        raw = '\n```json\n' + json.dumps({"answer": value}) + '\n```\n'
        deltas = list(raw)
        transport = httpx2.MockTransport(lambda _: sse(deltas))
        client = LLMClient(SETTINGS)
        client.__dict__["_async_http"] = httpx2.AsyncClient(transport=transport, **client._http_options())
        inspector = inspect()
        timing = []
        try:
            visible = [piece async for piece in stream_live_answer(
                prepared(AnswerStyle.TALKING_POINTS), client, 0, None, on_timing=timing.append, inspector=inspector,
            )]
        finally:
            await client.aclose()
        self.assertEqual(visible, [value])
        self.assertGreaterEqual(timing[0].first_visible_ms, 0)
        terminal = io.StringIO()
        sync_client = LLMClient(SETTINGS)
        sync_client.__dict__["_http"] = httpx2.Client(transport=transport, **sync_client._http_options())
        with (tempfile.TemporaryDirectory() as folder, chdir(ROOT), redirect_stdout(terminal),
              patch("interview_copilot.rag.answer.LLMClient", return_value=sync_client),
              patch("interview_copilot.rag.answer.token_runtime", return_value=nullcontext(RUNTIME))):
            report_path = Path(folder) / "answer.json"
            inspection_path = Path(folder) / "inspection.json"
            self.assertEqual(run_answer(QUESTION, profile="mobile", strategy=None, top_k=5, budget=1500,
                                        no_rag=True, settings=SETTINGS, output_json=report_path,
                                        inspect_json=inspection_path), 0)
            report = json.loads(report_path.read_text())
            cli_output = json.loads(inspection_path.read_text())["output"]
        self.assertEqual(report["answer"], value)
        self.assertGreaterEqual(report["timings_ms"]["first_displayed_content"], 0)
        self.assertIn(value, terminal.getvalue())
        self.assertNotIn('```json', terminal.getvalue())
        self.assertEqual(cli_output, json.loads(inspector.to_json())["output"])
        self.assertEqual(cli_output["raw_visible_model_text"], raw)
        self.assertEqual(cli_output["processed_text"], value)
        self.assertEqual(cli_output["transformations"], ["markdown_json_answer_unwrapped"])

    async def test_cancelled_wrapper_keeps_raw_only_in_redacted_inspection(self):
        arrived = asyncio.Event()
        client = LLMClient(SETTINGS)
        raw = '{"answer":"partial ' + SECRET

        async def deltas(*_):
            yield raw
            arrived.set()
            await asyncio.Future()

        visible = []
        inspector = inspect()

        async def collect():
            async for delta in stream_live_answer(prepared(), client, 0, None, inspector=inspector):
                visible.append(delta)

        with patch.object(client, "astream_messages", deltas):
            task = asyncio.create_task(collect())
            await asyncio.wait_for(arrived.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(visible, [])
        self.assertNotIn(SECRET, inspector.to_json())
        output = json.loads(inspector.to_json())["output"]
        self.assertEqual(output["raw_visible_model_text"], '{"answer":"partial [redacted]')
        self.assertEqual(output["processed_text"], "")
        self.assertEqual(output["transformations"], ["interrupted_answer_prefix_suppressed"])

    async def test_inspection_redacts_an_api_key_escaped_inside_a_wrapper(self):
        escaped = r"\u0053" + SECRET[1:]
        raw = '{"answer":"' + escaped + '"}'
        inspector = inspect()
        output = AnswerOutput(QUESTION)
        inspector.raw.append(raw)
        output.feed(raw)
        answer, _ = output.finish()
        inspector.visible.append(answer)
        inspector.format_change = output.format_change
        report = json.loads(inspector.to_json())["output"]
        self.assertEqual(report["processed_text"], "[redacted]")
        self.assertEqual(report["raw_visible_model_text"], "[redacted: encoded secret in raw model output]")
        self.assertEqual(report["transformations"], ["json_answer_unwrapped"])

    async def test_sse_disconnect_does_not_release_even_a_closed_wrapper(self):
        client = LLMClient(SETTINGS)
        client.__dict__["_async_http"] = httpx2.AsyncClient(
            transport=httpx2.MockTransport(lambda _: sse(['{"answer":"unconfirmed"}'], complete=False)),
            **client._http_options(),
        )
        inspector = inspect()
        visible = []
        try:
            with self.assertRaises(LLMStreamInterruptedError):
                async for delta in stream_live_answer(prepared(), client, 0, None, inspector=inspector):
                    visible.append(delta)
        finally:
            await client.aclose()
        self.assertEqual(visible, [])
        self.assertEqual(inspector.format_change, "interrupted_answer_prefix_suppressed")

    async def test_cli_malformed_and_interrupted_wrappers_have_no_visible_payload(self):
        for failure, expected, status in (
            (None, LLMOutputFormatError, "failed"),
            (KeyboardInterrupt, KeyboardInterrupt, "cancelled"),
        ):
            with self.subTest(status=status):
                def stream(*_):
                    yield '{"answer":"private partial'
                    if failure:
                        raise failure

                terminal = io.StringIO()
                with (tempfile.TemporaryDirectory() as folder, chdir(ROOT), redirect_stdout(terminal),
                      patch("interview_copilot.rag.answer.LLMClient") as factory,
                      patch("interview_copilot.rag.answer.token_runtime", return_value=nullcontext(RUNTIME))):
                    report = Path(folder) / "inspection.json"
                    factory.return_value.stream_messages.side_effect = stream
                    with self.assertRaises(expected):
                        run_answer(QUESTION, profile="mobile", strategy=None, top_k=5, budget=1500, no_rag=True,
                                   settings=SETTINGS, inspect_json=report)
                    data = json.loads(report.read_text())
                self.assertEqual(data["status"], status)
                self.assertEqual(data["output"]["processed_text"], "")
                self.assertNotIn("private partial", terminal.getvalue())

    async def test_repl_uses_the_same_wrapper_filter(self):
        terminal = io.StringIO()

        def stream(*_):
            yield '{"ans'
            self.assertNotIn('{"ans', terminal.getvalue())
            yield 'wer":"The normalized text."}'

        with (redirect_stdout(terminal), patch("interview_copilot.main.TerminalQuestionSource") as source,
              patch("interview_copilot.llm.client.LLMClient") as client):
            source.return_value.get_question.side_effect = (QUESTION, "quit")
            client.return_value.check_model.return_value = (True, "ready")
            client.return_value.stream_suggestion.side_effect = stream
            self.assertEqual(run_terminal(SETTINGS), 0)
        self.assertIn("Suggestion: The normalized text.", terminal.getvalue())
