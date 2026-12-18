import asyncio
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event as ThreadEvent
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx2

from interview_copilot.config import Settings
from interview_copilot.live import InspectionSettings, SessionPipeline, run_live_session
from interview_copilot.live_protocol import (
    MAX_COMMAND_BYTES,
    AnswerMetrics,
    Command,
    CommandError,
    CommandLines,
    CommandType,
    Event,
    GenerationConfiguration,
    JsonSessionOutput,
    QuestionNormalized,
    Retrieval,
    Transcript,
    parse_command,
)
from interview_copilot.llm.client import LLMClient, LLMError
from interview_copilot.llm.cloud import CloudSharing
from interview_copilot.question_detection import QuestionDetector
from interview_copilot.rag.inspection import GenerationInspection
from interview_copilot.rag.live_answer import LiveAnswerSession, stream_live_answer
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import AudioCaptureError, AudioSourceInfo, TranscriptionError, TranscriptionEvent


def command(kind, request_id):
    return json.dumps({"version": 1, "type": kind, "request_id": request_id}).encode("utf-8") + b"\n"


def regenerate(request_id, generation_id="g1", source="original", **fields):
    return json.dumps({
        "version": 1, "type": "answer.regenerate", "request_id": request_id,
        "regeneration": {"generation_id": generation_id, "source": source, **fields},
    }).encode() + b"\n"


class ProtocolModelTests(unittest.TestCase):
    def test_interpreted_question_exposes_intents_without_evidence_content(self):
        event = Event("practice", 1, QuestionNormalized("Explain Dart concurrency.", ("explanation", "trade-offs")))
        payload = json.loads(event.to_json())["payload"]
        self.assertEqual(payload, {"text": "Explain Dart concurrency.", "intents": ["explanation", "trade-offs"]})

    def test_typed_command_round_trip(self):
        for kind in CommandType:
            if kind is CommandType.REGENERATE:
                continue
            self.assertEqual(parse_command(command(kind, "req.1")), Command(kind, "req.1"))

    def test_regeneration_parameters_are_strict_and_do_not_echo_the_correction(self):
        correction = "What is a covering index?\nExplain index-only scans."
        request = parse_command(regenerate("retry", source="corrected", correction=correction))
        self.assertEqual(request.regeneration.correction, correction)
        for line in (
            regenerate("retry", source="original", correction=correction),
            regenerate("retry", source="corrected", correction="   "),
            regenerate("retry", source="corrected", correction="é" * 1025),
            regenerate("retry", source="corrected", correction="secret\ud800"),
            regenerate("retry", source="unknown"),
        ):
            with self.assertRaises(CommandError) as error:
                parse_command(line)
            self.assertEqual(error.exception.code, "invalid_command")
            self.assertNotIn("secret", str(error.exception))

    def test_strict_commands_do_not_reflect_untrusted_arguments(self):
        for line, code in (
            (b"\xff", "invalid_json"),
            (b'{"version":NaN}', "invalid_json"),
            (b'{"version":1,"version":1}', "invalid_json"),
            (b"[]", "invalid_command"),
            (b'{"version":1,"type":"answer.request","request_id":[]}', "invalid_command"),
            (b'{"version":1,"type":"session.start","request_id":"r","password":"SECRET"}', "invalid_command"),
            (b'{"version":true,"type":"session.start","request_id":"r"}', "unsupported_version"),
            (b'{"version":2,"type":"session.start","request_id":"r"}', "unsupported_version"),
            (b'{"version":1,"type":{},"request_id":"r"}', "unknown_command"),
        ):
            with self.subTest(line=line), self.assertRaises(CommandError) as raised:
                parse_command(line)
            self.assertEqual(raised.exception.code, code)
            self.assertNotIn("SECRET", str(raised.exception))
        self.assertEqual(raised.exception.request_id, "r")

    def test_fragmented_input_and_oversize_line_recovery(self):
        framer = CommandLines()
        ready = command("session.start", "s")
        self.assertEqual(list(framer.feed(ready[:10])), [])
        self.assertEqual(list(framer.feed(ready[10:])), [Command(CommandType.START, "s")])
        self.assertEqual(list(framer.feed(b"x" * MAX_COMMAND_BYTES)), [])
        errors = list(framer.feed(b"xx"))
        self.assertEqual([error.code for error in errors], ["line_too_long"])
        self.assertEqual(list(framer.feed(b"junk\n" + ready)), [Command(CommandType.START, "s")])
        self.assertIsNone(framer.finish())
        self.assertEqual(list(framer.feed(ready[:-1])), [])
        self.assertEqual(framer.finish().code, "invalid_json")

    def test_event_has_one_utf8_compatible_line_and_omits_inapplicable_ids(self):
        event = Event("fixed", 1, Transcript("Café \U0001f680\nnext", 133, False), segment_id="a")
        line = event.to_json()
        self.assertNotIn("\n", line)
        self.assertEqual(json.loads(line.encode("utf-8")), {
            "version": 1, "type": "transcription.partial", "session_id": "fixed", "seq": 1, "segment_id": "a",
            "payload": {"text": "Café \U0001f680\nnext", "timestamp_ms": 133, "final": False},
        })

    def test_cli_writes_only_json_lines_to_stdout(self):
        run = subprocess.run(
            [sys.executable, "-c", "from interview_copilot import main; main()", "live", "--json"],
            input=command("answer.request", "too-early") + command("session.stop", "stop"),
            capture_output=True, timeout=5, check=True,
        )
        events = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual([event["type"] for event in events], ["session.ready", "error", "session.stopped"])
        self.assertEqual(run.stderr, b"")


class QueuedSource:
    def __init__(self):
        self.items = asyncio.Queue()
        self.opened = False
        self.closed = False
        self.stopped = False

    async def events(self):
        self.opened = True
        try:
            while (item := await self.items.get()) is not None:
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            self.closed = True

    def request_stop(self):
        self.stopped = True
        self.items.put_nowait(None)

    def transcript(self, kind, segment, text, stamp=0):
        self.items.put_nowait(TranscriptionEvent(kind, segment, text, stamp))


class EventLog(io.StringIO):
    def __init__(self):
        super().__init__()
        self.events = []
        self.ready = asyncio.Queue()
        self.flushes = 0
        self.disconnect = False

    def write(self, text):
        if self.disconnect:
            raise BrokenPipeError
        event = json.loads(text)
        self.events.append(event)
        self.ready.put_nowait(event)
        return super().write(text)

    def flush(self):
        self.flushes += 1

    async def wait_for(self, kind):
        while (event := await self.ready.get())["type"] != kind:
            pass
        return event


@asynccontextmanager
async def live(source, *, pipeline=None, stream=None, detector=None, validate_audio=None):
    if pipeline is None:
        @asynccontextmanager
        async def pipeline(report):
            assert report is None
            yield SessionPipeline("mobile", "model", "bm25", stream)

    reader, writer = os.pipe()
    events = EventLog()
    logs = io.StringIO()
    task = asyncio.create_task(run_live_session(
        source, None, reader, protocol=JsonSessionOutput(events, logs), open_pipeline=pipeline,
        detector=detector, validate_audio=validate_audio,
    ))
    try:
        yield writer, events, logs, task
    finally:
        os.close(writer)
        try:
            await asyncio.wait_for(task, 3)
        finally:
            os.close(reader)


class LiveProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_compound_question_makes_one_cloud_generation_and_never_sends_raw_history(self):
        for share_recent in (False, True):
            with self.subTest(share_recent=share_recent):
                await self.check_compound_cloud_generation(share_recent)

    async def check_compound_cloud_generation(self, share_recent):
        source = QueuedSource()
        root = Path(__file__).resolve().parents[1] / "knowledge"
        settings = Settings("http://127.0.0.1:1234/v1", "fixture-sonnet", "fixture-key", 0, 384, 5, 120, 0, False,
                            generation_provider="anthropic")
        runtime = TokenRuntime(EstimatedTokenCounter(), 8192, settings.model)
        session = LiveAnswerSession(settings, load_profiles(root)["mobile"], runtime, None,
                                    sharing=CloudSharing(authorized=True, question=True, recent_context=share_recent))
        client = Mock()

        async def fake_cloud_response(messages, metrics):
            yield "A simulated answer."

        client.astream_messages.side_effect = fake_cloud_response

        async def stream(snapshot, metrics, emit):
            prepared = session.prepare(snapshot, recent_question=metrics.recent_question)
            emit(QuestionNormalized(prepared.question, prepared.intent_kinds))
            async for delta in stream_live_answer(prepared, client, perf_counter(), None):
                yield delta

        @asynccontextmanager
        async def pipeline(report):
            configuration = GenerationConfiguration("mobile", settings.model, "natural", "C1", "adaptive", "mixed", "anthropic")
            yield SessionPipeline("mobile", settings.model, "disabled", stream, configuration=configuration)

        first = "How would you structure a large Flutter application using Clean Architecture and modularization?"
        tail = "Explain the main trade-offs."
        async with asyncio.timeout(3), live(source, pipeline=pipeline, detector=QuestionDetector()) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await events.wait_for("session.started")
            source.transcript("final", "history", "Raw conversation sentinel from a separate turn.", 100)
            source.transcript("partial", "one", first, 200)
            source.transcript("partial", "two", "Explain the", 300)
            source.transcript("final", "one", first, 200)
            source.transcript("final", "two", tail, 300)
            detected = await events.wait_for("question.detected")
            self.assertEqual(detected["payload"]["text"], f"{first}\n{tail}")
            self.assertEqual(detected["payload"]["segment_ids"], ["one", "two"])
            await events.wait_for("answer.completed")
            client.astream_messages.assert_called_once()
            source.transcript("final", "two", tail, 300)
            source.transcript("partial", "late", "Give me an", 350)
            source.transcript("partial", "late", "Give me an exam", 350)
            source.transcript("final", "late", "Give me an example.", 350)
            await events.wait_for("transcription.final")
            source.transcript("final", "three", "And how would you test it?", 500)
            await events.wait_for("answer.completed")
            os.write(writer, command("session.stop", "stop"))
            self.assertEqual(await task, 0)
        self.assertEqual(client.astream_messages.call_count, 2)
        self.assertEqual(sum(event["type"] == "question.detected" for event in events.events), 2)
        first_call, follow_up_call = (repr(call.args[0]) for call in client.astream_messages.call_args_list)
        self.assertIn(first, first_call)
        self.assertIn(tail, first_call)
        self.assertEqual(first in follow_up_call, share_recent)
        self.assertNotIn("Raw conversation sentinel", first_call + follow_up_call)
        self.assertNotIn("Give me an example", first_call + follow_up_call)

    async def test_independent_questions_in_one_asr_final_have_separate_answers_and_ids(self):
        source = QueuedSource()
        first = "What is eventual consistency?"
        second = "How do Dart isolates pass messages?"

        async def stream(snapshot, timing, emit):
            yield snapshot[-1].text

        async with asyncio.timeout(3), live(source, stream=stream, detector=QuestionDetector()) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await events.wait_for("session.started")
            source.transcript("final", "one", f"{first} {second}", 100)
            await events.wait_for("answer.completed")
            await events.wait_for("answer.completed")
            questions = [e["payload"] for e in events.events if e["type"] == "question.detected"]
            answers = [e["payload"] for e in events.events if e["type"] == "answer.started"]
            self.assertEqual([q["text"] for q in questions], [first, second])
            self.assertEqual([a["original"] for a in answers], [first, second])
            self.assertEqual([q["question_id"] for q in questions], [a["question_id"] for a in answers])
            self.assertNotEqual(answers[0]["question_id"], answers[1]["question_id"])
            os.write(writer, regenerate("replay-second", generation_id="g2"))
            regenerated = await events.wait_for("answer.started")
            self.assertEqual(regenerated["payload"]["question_id"], answers[1]["question_id"])
            await events.wait_for("answer.completed")
            os.write(writer, command("session.stop", "stop"))
            self.assertEqual(await task, 0)

    async def test_regeneration_uses_the_requested_version_and_serializes_requests(self):
        source = QueuedSource()
        first_active = asyncio.Event()
        seen = []

        async def stream(snapshot, timing, emit):
            seen.append((tuple(event.text for event in snapshot), timing.fixed_question))
            emit(QuestionNormalized(timing.fixed_question or "What is a database index?"))
            yield "Fixture"
            if len(seen) == 1:
                await first_active.wait()
            if timing.fixed_question == "Fictional failure?":
                raise ValueError("fixture failure")

        async with asyncio.timeout(3), live(source, stream=stream) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await events.wait_for("session.started")
            original = "What is a data base indecks?"
            source.transcript("final", "one", original, 100)
            await events.wait_for("transcription.final")
            os.write(writer, command("answer.request", "first"))
            first = await events.wait_for("answer.started")
            await events.wait_for("answer.delta")
            os.write(writer, regenerate("busy"))
            self.assertEqual((await events.wait_for("error"))["payload"]["code"], "answer_in_progress")
            os.write(writer, command("answer.cancel", "cancel"))
            self.assertEqual((await events.wait_for("answer.cancelled"))["generation_id"], "g1")
            source.transcript("final", "two", "What is new?", 200)
            await events.wait_for("transcription.final")
            for mode, expected, fields in (
                ("original", original, {}),
                ("interpreted", "What is a database index?", {}),
                ("corrected", "What is a covering index?", {"correction": "What is a covering index?"}),
                ("corrected", "Fictional failure?", {"correction": "Fictional failure?"}),
            ):
                retry = regenerate(f"retry-{len(seen)}", source=mode, **fields)
                os.write(writer, retry + retry)
                started = await events.wait_for("answer.started")
                self.assertEqual(started["payload"]["question_id"], first["payload"]["question_id"])
                self.assertEqual(started["payload"]["original"], original)
                self.assertEqual(started["payload"]["provenance"]["input_text"], expected)
                if expected == "Fictional failure?":
                    self.assertEqual((await events.wait_for("error"))["generation_id"], started["generation_id"])
                else:
                    await events.wait_for("answer.completed")
                self.assertEqual(seen[-1], ((original,), expected))
            os.write(writer, command("session.stop", "stop"))
            self.assertEqual(await task, 0)
            self.assertEqual(len(seen), 5)

    async def test_inspection_delivery_survives_the_next_generation(self):
        source = QueuedSource()
        first_serializing = asyncio.Event()
        release_first = ThreadEvent()
        loop = asyncio.get_running_loop()
        serialize = GenerationInspection.to_json

        def delay_first(report):
            if report.generation_id == "g1":
                loop.call_soon_threadsafe(first_serializing.set)
                if not release_first.wait(3):
                    raise ValueError("fixture did not release first report")
            return serialize(report)

        async def stream(snapshot, timing, emit):
            yield "Fixture answer"

        @asynccontextmanager
        async def pipeline(report):
            yield SessionPipeline("mobile", "model", "bm25", stream,
                                  InspectionSettings("mobile", "natural", "bm25", "fixture"))

        with patch.object(GenerationInspection, "to_json", delay_first):
            async with asyncio.timeout(3), live(source, pipeline=pipeline) as (writer, events, _, task):
                try:
                    os.write(writer, command("session.start", "start"))
                    await events.wait_for("session.started")
                    for segment, question in (("one", "What is a widget?"), ("two", "What is a future?")):
                        source.transcript("final", segment, question)
                        await events.wait_for("transcription.final")
                        os.write(writer, command("answer.request", segment))
                        await events.wait_for("answer.completed")
                        if segment == "one":
                            await first_serializing.wait()
                    latest = await events.wait_for("answer.inspection")
                    self.assertEqual(latest["generation_id"], "g2")
                finally:
                    release_first.set()
                os.write(writer, command("session.stop", "stop"))
                self.assertEqual(await task, 0)
                for id in ("g1", "g2"):
                    with self.subTest(generation=id):
                        payloads = [e["payload"] for e in events.events
                                    if e["type"] == "answer.inspection" and e["generation_id"] == id]
                        self.assertTrue(payloads[-1]["final"])
                        self.assertFalse(payloads[-1]["unavailable"])
                        report = json.loads("".join(item["text"] for item in payloads))
                        started = next(e for e in events.events
                                       if e["type"] == "answer.started" and e["generation_id"] == id)
                        self.assertEqual(report["question_id"], started["payload"]["question_id"])
                self.assertEqual(events.events[-1]["type"], "session.stopped")

    async def test_generation_failure_codes_and_manual_recovery(self):
        private_detail = "fixture-secret"

        class StalledStream(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"type":"message.delta","content":"partial"}\n\n'
                raise httpx2.ReadTimeout(private_detail)

        stalled_response = httpx2.Response(200, stream=StalledStream())
        scenarios = (
            (httpx2.ConnectError(private_detail), "lm_server_unavailable"),
            (httpx2.ConnectTimeout(private_detail), "lm_connection_timeout"),
            (stalled_response, "lm_response_timeout"),
            (httpx2.Response(200, text='data: {"type":"message.delta","content":"partial"}\n\n'), "lm_stream_interrupted"),
            (httpx2.Response(200, text='data: ["fixture-secret"]\n\n'), "lm_invalid_response"),
            (httpx2.Response(200, headers={"content-type": "text/html"}, text=private_detail), "lm_invalid_response"),
            (httpx2.Response(500, json={"error": private_detail}), "lm_http_error"),
            (httpx2.Response(404, json={"error": {"code": "model_not_found", "message": private_detail}}), "lm_model_unavailable"),
            (httpx2.Response(404, json={"error": private_detail}), "lm_http_error"),
            (httpx2.Response(200, text='data: {"type":"error","error":{"message":"fixture-secret"}}\n\n'), "lm_server_error"),
        )
        for first, code in scenarios:
            with self.subTest(code=code):
                requests = 0

                async def respond(request):
                    nonlocal requests
                    requests += 1
                    if requests == 1:
                        if isinstance(first, Exception):
                            raise first
                        return first
                    return httpx2.Response(200, text=(
                        'data: {"type":"message.delta","content":"Recovered answer."}\n\n'
                        'data: {"type":"chat.end","result":{}}\n\n'
                    ))

                client = LLMClient(replace(Settings.from_env(), backend="native"))
                client.__dict__["_async_http"] = httpx2.AsyncClient(
                    base_url="http://127.0.0.1:1234/api/v1/", transport=httpx2.MockTransport(respond),
                )
                source = QueuedSource()

                async def stream(snapshot, timing, emit):
                    async for piece in client.astream_messages([
                        {"role": "system", "content": "Fixture."}, {"role": "user", "content": snapshot[-1].text},
                    ]):
                        yield piece

                try:
                    async with asyncio.timeout(3), live(source, stream=stream) as (writer, events, logs, task):
                        await events.wait_for("session.ready")
                        os.write(writer, command("session.start", "start"))
                        await events.wait_for("session.started")
                        source.transcript("final", "one", "What is a widget?", 100)
                        await events.wait_for("transcription.final")
                        os.write(writer, command("answer.request", "failed"))
                        failure = await events.wait_for("error")
                        self.assertEqual(failure["payload"]["code"], code)
                        self.assertFalse(failure["payload"]["fatal"])
                        self.assertEqual(requests, 1)
                        if first is stalled_response:
                            self.assertTrue(any(event["type"] == "answer.delta" for event in events.events))
                        source.transcript("final", "two", "What is a future?", 200)
                        await events.wait_for("transcription.final")
                        os.write(writer, command("answer.request", "recovered"))
                        self.assertEqual((await events.wait_for("answer.completed"))["generation_id"], "g2")
                        self.assertEqual(requests, 2)
                        self.assertNotIn(private_detail, events.getvalue() + logs.getvalue())
                        os.write(writer, command("session.stop", "stop"))
                        self.assertEqual(await task, 0)
                finally:
                    await client.aclose()

    async def test_source_is_validated_and_reported_before_capture(self):
        source = QueuedSource()

        async def validate():
            self.assertFalse(source.opened)
            return AudioSourceInfo("app:org.example.player", "Player", "org.example.player")

        async with asyncio.timeout(3), live(source, validate_audio=validate) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            started = await events.wait_for("session.started")
            self.assertEqual(started["payload"]["audio_source"], {
                "id": "app:org.example.player", "name": "Player", "bundle_id": "org.example.player",
            })
            source.items.put_nowait(AudioCaptureError("audio_source_disconnected", "Selected source disconnected."))
            error = await events.wait_for("error")
            self.assertEqual(error["payload"]["code"], "audio_source_disconnected")
            self.assertTrue(error["payload"]["fatal"])
            self.assertEqual(await task, 1)

    async def test_denial_in_source_preflight_does_not_open_pipeline(self):
        source = QueuedSource()

        async def validate():
            raise AudioCaptureError("audio_permission_denied", "Check audio access.")

        @asynccontextmanager
        async def pipeline(report):
            yield self.fail("An unavailable audio source must not start the pipeline")

        async with asyncio.timeout(3), live(source, pipeline=pipeline, validate_audio=validate) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            event = await events.wait_for("error")
            self.assertEqual(event["request_id"], "start")
            self.assertEqual(event["payload"]["code"], "audio_permission_denied")
            self.assertEqual(await task, 1)
            self.assertFalse(source.opened)

    async def test_stop_cancels_source_validation(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()
        source = QueuedSource()

        async def validate():
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async with asyncio.timeout(3), live(source, validate_audio=validate) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await started.wait()
            os.write(writer, command("session.stop", "stop"))
            await cancelled.wait()
            self.assertEqual((await events.wait_for("session.stopped"))["payload"]["reason"], "requested")
            self.assertEqual(await task, 0)
            self.assertFalse(source.opened)

    async def test_transcription_stream_order_metrics_and_generation_ids(self):
        source = QueuedSource()

        async def stream(snapshot, timing, emit):
            self.assertEqual(snapshot[-1].segment_id, "s1")
            emit(QuestionNormalized("Explain Dart concurrency."))
            emit(Retrieval("bm25", False, 2, 1, 0, 0))
            yield "Use isolated "
            yield "workers.\n"
            emit(AnswerMetrics(1.0, None, 2.0, 12.0, 35.0, 39.0, 1.0))

        async with asyncio.timeout(3), live(source, stream=stream) as (writer, events, logs, task):
            await events.wait_for("session.ready")
            self.assertFalse(source.opened)
            os.write(writer, command("session.start", "start"))
            self.assertEqual((await events.wait_for("session.started"))["request_id"], "start")
            source.transcript("partial", "s1", "Explain dart")
            partial = await events.wait_for("transcription.partial")
            source.transcript("partial", "s1", "Explain dart")
            source.transcript("final", "s1", "Explain dart concurrency.")
            final = await events.wait_for("transcription.final")
            self.assertEqual((partial["segment_id"], final["segment_id"]), ("s1", "s1"))
            for answer_id in ("one", "two"):
                os.write(writer, command("answer.request", answer_id))
                await events.wait_for("answer.completed")
            os.write(writer, command("session.stop", "stop"))
            stopped = await events.wait_for("session.stopped")
            self.assertEqual((stopped["payload"]["reason"], stopped["request_id"]), ("requested", "stop"))
            self.assertEqual(await task, 0)

        self.assertEqual(len([e for e in events.events if e["type"] == "transcription.partial"]), 1)
        self.assertEqual(events.flushes, len(events.events))
        self.assertEqual([event["seq"] for event in events.events], list(range(1, len(events.events) + 1)))
        self.assertEqual(len({event["session_id"] for event in events.events}), 1)
        for generation_id, request_id in (("g1", "one"), ("g2", "two")):
            generation = [event for event in events.events if event.get("generation_id") == generation_id]
            self.assertEqual([event["type"] for event in generation], [
                "answer.started", "question.normalized", "retrieval.completed", "answer.delta",
                "answer.delta", "answer.metrics", "answer.completed",
            ])
            self.assertEqual({event["request_id"] for event in generation}, {request_id})
            self.assertEqual(generation[1]["segment_id"], "s1")
            self.assertEqual("".join(event["payload"]["text"] for event in generation[3:5]), "Use isolated workers.\n")
        self.assertTrue(source.stopped)
        self.assertTrue(source.closed)
        self.assertEqual(logs.getvalue(), "")

    async def test_invalid_commands_and_session_states_leave_transport_usable(self):
        source = QueuedSource()
        async with asyncio.timeout(3), live(source) as (writer, events, _, task):
            await events.wait_for("session.ready")
            os.write(writer, b"wrong\n" + command("answer.request", "early"))
            self.assertEqual((await events.wait_for("error"))["payload"]["code"], "invalid_json")
            self.assertEqual((await events.wait_for("error"))["request_id"], "early")
            os.write(writer, command("session.start", "open"))
            await events.wait_for("session.started")
            for kind, code in (
                ("session.start", "invalid_state"), ("answer.request", "no_transcript"),
                ("answer.cancel", "no_active_answer"),
            ):
                os.write(writer, command(kind, "rejected"))
                error = await events.wait_for("error")
                self.assertEqual(error["payload"]["code"], code)
                self.assertFalse(error["payload"]["fatal"])
                self.assertEqual(error["request_id"], "rejected")
            os.write(writer, command("session.stop", "stop"))
            self.assertEqual(await task, 0)

    async def test_cancel_before_first_step_is_terminal_and_capture_continues(self):
        source = QueuedSource()

        async def stream(snapshot, timing, emit):
            self.assertEqual(snapshot[-1].segment_id, "later")
            yield "Answer after cancellation."

        async with asyncio.timeout(3), live(source, stream=stream) as (writer, events, _, task):
            os.write(writer, command("session.start", "open"))
            await events.wait_for("session.started")
            source.transcript("final", "old", "Explain test isolation.", 100)
            await events.wait_for("transcription.final")
            os.write(writer, b"".join((
                command("answer.request", "answer"), command("answer.request", "busy"), command("answer.cancel", "cancel"),
            )))
            self.assertEqual((await events.wait_for("error"))["payload"]["code"], "answer_in_progress")
            cancelled = await events.wait_for("answer.cancelled")
            self.assertEqual(cancelled["generation_id"], "g1")
            self.assertEqual(cancelled["request_id"], "answer")
            self.assertEqual(cancelled["payload"], {"reason": "requested", "cancel_request_id": "cancel"})
            self.assertFalse(source.stopped)
            source.transcript("final", "later", "What about database tests?", 200)
            await events.wait_for("transcription.final")
            os.write(writer, command("answer.request", "answer2"))
            self.assertEqual((await events.wait_for("answer.completed"))["generation_id"], "g2")
            os.write(writer, command("session.stop", "stop"))
            self.assertEqual(await task, 0)

    async def test_stop_cancels_stream_and_waits_for_resources(self):
        source = QueuedSource()
        closed_stream = asyncio.Event()
        closed_pipeline = asyncio.Event()

        async def stream(snapshot, timing, emit):
            try:
                yield "First delta"
                await asyncio.Future()
            finally:
                closed_stream.set()

        @asynccontextmanager
        async def pipeline(report):
            try:
                yield SessionPipeline("ai", "model", "bm25", stream)
            finally:
                self.assertTrue(source.closed)
                self.assertTrue(closed_stream.is_set())
                closed_pipeline.set()

        async with asyncio.timeout(3), live(source, pipeline=pipeline) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await events.wait_for("session.started")
            source.transcript("final", "question", "Compare two message queues.")
            await events.wait_for("transcription.final")
            os.write(writer, command("answer.request", "answer"))
            await events.wait_for("answer.delta")
            os.write(writer, command("session.stop", "stop"))
            self.assertEqual((await events.wait_for("answer.cancelled"))["payload"]["reason"], "session_stopped")
            await events.wait_for("session.stopped")
            self.assertTrue(closed_pipeline.is_set())
            self.assertEqual(await task, 0)

    async def test_stop_during_startup_does_not_open_capture(self):
        source = QueuedSource()
        preparing, resume, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        @asynccontextmanager
        async def pipeline(report):
            preparing.set()
            await resume.wait()
            try:
                yield SessionPipeline("ai", "model", "bm25", None)
            finally:
                closed.set()

        async with asyncio.timeout(3), live(source, pipeline=pipeline) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await preparing.wait()
            os.write(writer, command("answer.request", "too-early"))
            self.assertEqual((await events.wait_for("error"))["payload"]["code"], "invalid_state")
            os.write(writer, command("session.stop", "stop"))
            await asyncio.sleep(0)
            resume.set()
            await events.wait_for("session.stopped")
            self.assertTrue(closed.is_set())
            self.assertFalse(source.opened)
            self.assertEqual(await task, 0)

    async def test_automatic_detection_correlates_segments_and_defers_while_busy(self):
        source = QueuedSource()

        async def stream(snapshot, timing, emit):
            yield "A streamed answer."
            await asyncio.Future()

        async with asyncio.timeout(3), live(source, stream=stream, detector=QuestionDetector()) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await events.wait_for("session.started")
            source.transcript("final", "s1", "How would you design a?", 100)
            source.transcript("final", "s2", "database for a phone?", 200)
            detected = await events.wait_for("question.detected")
            self.assertEqual(detected["payload"]["segment_ids"], ["s1", "s2"])
            answer = await events.wait_for("answer.started")
            self.assertEqual(answer["payload"]["origin"], "automatic")
            self.assertEqual(answer["payload"]["segment_ids"], ["s1", "s2"])
            self.assertEqual(answer["payload"]["question_id"], detected["payload"]["question_id"])
            self.assertEqual(answer["payload"]["timestamp_ms"], detected["payload"]["timestamp_ms"])
            self.assertEqual(answer["payload"]["original"], detected["payload"]["text"])
            self.assertNotIn("request_id", answer)
            source.transcript("final", "s3", "And how would you test it?", 300)
            self.assertTrue((await events.wait_for("question.detected"))["payload"]["deferred"])
            os.write(writer, command("session.stop", "stop"))
            self.assertEqual(await task, 0)
        self.assertEqual(sum(event["type"] == "answer.started" for event in events.events), 1)

    async def test_latest_pending_question_replaces_and_runs_after_completion(self):
        source = QueuedSource()
        finish = asyncio.Event()

        async def stream(snapshot, timing, emit):
            yield snapshot[-1].text
            if snapshot[-1].segment_id == "1":
                await finish.wait()

        async with asyncio.timeout(3), live(source, stream=stream, detector=QuestionDetector()) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await events.wait_for("session.started")
            source.transcript("final", "1", "One, what is Flutter, and why is it used?", 100)
            await events.wait_for("answer.delta")
            source.transcript("final", "2", "What about widgets?", 200)
            self.assertTrue((await events.wait_for("question.detected"))["payload"]["deferred"])
            source.transcript("final", "3", "Two, what is Dart, and why does Flutter use it?", 300)
            replacement = await events.wait_for("question.detected")
            self.assertTrue(replacement["payload"]["deferred"])
            self.assertEqual(replacement["payload"]["replaces_segment_ids"], ["2"])
            finish.set()
            one = await events.wait_for("answer.completed")
            two = await events.wait_for("answer.started")
            self.assertLess(one["seq"], two["seq"])
            self.assertEqual(two["payload"]["segment_ids"], ["3"])
            self.assertEqual(two["payload"]["question_id"], replacement["payload"]["question_id"])
            self.assertEqual(two["generation_id"], "g2")
            await events.wait_for("answer.completed")
            os.write(writer, command("session.stop", "stop"))
            self.assertEqual(await task, 0)

    async def test_errors_are_sanitized_and_session_failure_has_ordered_shutdown(self):
        source = QueuedSource()

        async def stream(snapshot, timing, emit):
            yield "Partial answer"
            raise LLMError("private candidate path /tmp/SECRET", hint="request contains SECRET")

        async with asyncio.timeout(3), live(source, stream=stream) as (writer, events, logs, task):
            os.write(writer, command("session.start", "start"))
            await events.wait_for("session.started")
            source.transcript("final", "s1", "Explain events.")
            await events.wait_for("transcription.final")
            os.write(writer, command("answer.request", "answer"))
            error = await events.wait_for("error")
            self.assertEqual((error["generation_id"], error["payload"]["code"]), ("g1", "answer_failed"))
            self.assertFalse(error["payload"]["fatal"])
            source.items.put_nowait(TranscriptionError("SECRET /tmp/private-name"))
            error = await events.wait_for("error")
            self.assertEqual(error["payload"]["code"], "transcription_failed")
            self.assertTrue(error["payload"]["fatal"])
            self.assertEqual((await events.wait_for("session.stopped"))["payload"]["reason"], "error")
            self.assertEqual(await task, 1)
            self.assertNotIn("SECRET", events.getvalue() + logs.getvalue())

    async def test_startup_error_is_fatal_and_correlated_with_start_request(self):
        source = QueuedSource()

        @asynccontextmanager
        async def pipeline(report):
            yield await fail_startup()

        async def fail_startup():
            raise OSError("SECRET")

        async with asyncio.timeout(3), live(source, pipeline=pipeline) as (writer, events, logs, task):
            os.write(writer, command("session.start", "start"))
            error = await events.wait_for("error")
            self.assertEqual(error["request_id"], "start")
            self.assertEqual(error["payload"]["code"], "startup_failed")
            self.assertTrue(error["payload"]["fatal"])
            self.assertEqual(await task, 1)
            self.assertEqual(events.events[-1]["payload"]["reason"], "error")
            self.assertFalse(source.opened)
            self.assertNotIn("SECRET", events.getvalue() + logs.getvalue())

    async def test_eof_without_a_start_command_never_opens_capture(self):
        source = QueuedSource()
        async with live(source) as (writer, events, _, task):
            await asyncio.wait_for(events.wait_for("session.ready"), 3)
        self.assertEqual(await task, 0)
        self.assertFalse(source.opened)
        self.assertEqual(events.events[-1]["payload"]["reason"], "eof")

    async def test_closed_output_pipe_stops_capture(self):
        source = QueuedSource()
        async with asyncio.timeout(3), live(source) as (writer, events, _, task):
            os.write(writer, command("session.start", "start"))
            await events.wait_for("session.started")
            events.disconnect = True
            source.transcript("final", "s1", "A transcript after the client disconnects.")
            self.assertEqual(await task, 0)
            self.assertTrue(source.stopped)
            self.assertTrue(source.closed)

    async def test_pipeline_reports_native_timing_independently_of_terminal_rendering(self):
        prepared = SimpleNamespace(question="How does an index work?",
                                   prompt=SimpleNamespace(messages=(), technical=None, professional=None))
        client = Mock()

        async def pieces(messages, metrics):
            metrics.started_at = 10.0
            yield "A visible answer."
            metrics.total = 0.06

        client.astream_messages.side_effect = pieces
        observed = []
        with patch("interview_copilot.rag.live_answer.perf_counter", side_effect=(10.02, 10.07)):
            self.assertEqual([p async for p in stream_live_answer(
                prepared, client, 9.95, None, on_timing=observed.append,
            )], ["A visible answer."])
        self.assertAlmostEqual(observed[0].first_visible_ms, 20)
        self.assertAlmostEqual(observed[0].generation_ms, 60)
        self.assertAlmostEqual(observed[0].end_to_end_ms, 120)
