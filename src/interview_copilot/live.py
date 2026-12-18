"""Live system transcription and interview suggestions."""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import signal
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    ExitStack,
    aclosing,
    asynccontextmanager,
    nullcontext,
    redirect_stdout,
    suppress,
)
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_OID, uuid5

from .answer_presentation import EnglishLevel, add_presentation_arguments

from .config import CLOUD_PROVIDERS, Settings
from .conversation import ConversationContextManager
from .live_protocol import (
    AnswerCancelled,
    AnswerCompleted,
    AnswerDelta,
    AnswerInspection,
    AnswerMetrics,
    AnswerStarted,
    Command,
    CommandError,
    CommandLines,
    CommandType,
    Error,
    GenerationConfiguration,
    GenerationProvenance,
    Regenerate,
    JsonSessionOutput,
    Payload,
    QuestionDetected,
    QuestionNormalized,
    Retrieval,
    SessionReady,
    SessionStarted,
    SessionStarting,
    SessionStopped,
    TechnicalSource,
    Transcript,
)
from .live_terminal import LiveTerminal, TerminalSessionOutput
from .llm.client import LLMClient, LLMError, describe_failure
from .llm.cloud import CloudSharing, add_cloud_arguments
from .llm.cloud import cloud_provider
from .llm.openai_provider import OpenAIError
from .llm.streaming import StreamMetrics
from .rag.inspection import GenerationInspection
from .question_detection import (
    DEFAULT_QUESTION_SILENCE_MS, DetectedQuestion, QuestionDecision, QuestionDetector, contextual_manual_question,
)
from .transcription.source import (
    AudioCaptureError, AudioSourceInfo, SwiftTranscriptionSource, TranscriptionError, TranscriptionEvent,
    TranscriptionSource,
)

type TranscriptStream = Callable[[str, StreamMetrics], AsyncGenerator[str, None]]
type Snapshot = tuple[TranscriptionEvent, ...]
type SnapshotStream = Callable[[Snapshot, StreamMetrics], AsyncGenerator[str, None]]
type PipelineStream = Callable[[Snapshot, StreamMetrics, Callable[[Payload], None]], AsyncGenerator[str, None]]
type SessionOutput = TerminalSessionOutput | JsonSessionOutput
type StopReason = Literal["requested", "eof", "interrupted", "source_ended", "error"]


@dataclass(frozen=True, slots=True)
class InspectionSettings:
    profile: str
    style: str
    strategy: str
    key: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class SessionPipeline:
    profile: str
    model: str
    strategy: str
    stream: PipelineStream
    inspection: InspectionSettings | None = None
    configuration: GenerationConfiguration | None = None


@dataclass(slots=True)
class Generation:
    id: str
    request_id: str | None
    segment_id: str
    entered: bool = False
    cancellation: AnswerCancelled | None = None


@dataclass(slots=True)
class GenerationQuestion:
    original: TranscriptionEvent
    segments: tuple[str, ...]
    part: int
    interpreted: str | None = None


def _live_question_id(session_id: str, first_segment_id: str, part: int = 0) -> str:
    identity = (session_id, first_segment_id, part) if part else (session_id, first_segment_id)
    return uuid5(NAMESPACE_OID, repr(identity)).hex


class GenerationTrigger:
    """Start suggestions from frozen snapshots, one at a time."""

    def __init__(
        self,
        context: ConversationContextManager,
        stream: TranscriptStream | None,
        terminal: LiveTerminal,
        *, snapshot_stream: SnapshotStream | None = None, pipeline_stream: PipelineStream | None = None,
        output: SessionOutput | None = None, on_idle: Callable[[], None] | None = None,
        inspection: InspectionSettings | None = None, configuration: GenerationConfiguration | None = None,
    ) -> None:
        self._context = context
        self._stream = stream
        self._snapshot_stream = snapshot_stream
        self._pipeline_stream = pipeline_stream
        self._output = output if output is not None else TerminalSessionOutput(terminal)
        self._on_idle = on_idle
        self._inspection = inspection
        self._configuration = configuration
        self._questions: dict[str, GenerationQuestion] = {}
        self._regeneration_requests: set[str] = set()
        self._cloud_requests: set[str] = set()
        # (timestamp, segments, interpreted question, generation id, completed English answer or None)
        self._recent_cloud_question: tuple[int, tuple[str, ...], str, str, str | None] | None = None
        self._inspection_tasks: set[asyncio.Task[None]] = set()
        self._task: asyncio.Task[None] | None = None
        self._generation: Generation | None = None
        self._next_generation = 1
        self._stopping = False

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def request(
        self, snapshot: Snapshot | None = None, *, request_id: str | None = None,
        origin: Literal["manual", "automatic"] = "manual", segment_ids: tuple[str, ...] = (),
        classification: str | None = None, provenance: GenerationProvenance | None = None, part: int = 0,
    ) -> bool:
        if self._stopping or request_id in self._cloud_requests:
            return False
        if self.active:
            self._reject("answer_in_progress", "A suggestion is already in progress.", request_id)
            return False
        metrics = StreamMetrics(fixed_question=provenance.input_text if provenance else None)
        if snapshot is None:
            snapshot = self._context.snapshot()
        if not snapshot:
            self._reject("no_transcript", "Waiting for recent speech.", request_id)
            return False

        generation = Generation(f"g{self._next_generation}", request_id, snapshot[-1].segment_id)
        self._next_generation += 1
        self._generation = generation
        segments = segment_ids or (generation.segment_id,)
        session_id = self._output.session_id if isinstance(self._output, JsonSessionOutput) else None
        question_id = _live_question_id(session_id, segments[0], part) if session_id is not None else None
        if self._configuration is not None and self._configuration.provider in CLOUD_PROVIDERS:
            if request_id is not None:
                self._cloud_requests.add(request_id)
            if self._recent_cloud_question is not None:
                stamp, previous_segments, text, _, answer = self._recent_cloud_question
                age = snapshot[-1].timestamp_ms - stamp
                if 0 < age <= self._context.WINDOW_SECONDS * 1000 and not set(segments).intersection(previous_segments):
                    metrics.recent_question = text
                    metrics.recent_answer = answer
        if session_id is not None:
            self._questions[generation.id] = GenerationQuestion(snapshot[-1], segments, part)
        if self._inspection is not None and session_id is not None and question_id is not None:
            metrics.inspector = GenerationInspection(
                session_id, question_id, generation.id, {
                    "original": snapshot[-1].text, "interpreted": None, "corrections": None, "intents": None,
                    "classification": classification, "estimated_complexity": None, "origin": origin, "segment_ids": segments,
                }, self._inspection.profile, self._inspection.style, self._inspection.key,
                requested_strategy=self._inspection.strategy,
                interview_type=self._configuration.interview_type if self._configuration else None,
            )
        if metrics.inspector is not None and provenance is not None:
            metrics.inspector.question.update(source=provenance.source, source_generation_id=provenance.source_generation_id,
                                              input_text=provenance.input_text)
        self._task = asyncio.create_task(self._generate(snapshot, metrics, generation))
        if self._on_idle is not None:
            self._task.add_done_callback(lambda _: self._on_idle())
        self._emit(
            generation, AnswerStarted(origin, segments, question_id=question_id, original=snapshot[-1].text,
                                      timestamp_ms=snapshot[-1].timestamp_ms, provenance=provenance,
                                      configuration=self._configuration),
            with_segment=True,
        )
        return True

    def regenerate(self, request: Regenerate, request_id: str) -> None:
        if request_id in self._regeneration_requests:
            return
        if self.active:
            self._reject("answer_in_progress", "Wait for the current suggestion or cancel it before regenerating.", request_id)
            return
        previous = self._questions.get(request.generation_id)
        if previous is None:
            self._reject("unknown_generation", "Choose a version from this live session.", request_id)
            return
        text = {"original": previous.original.text, "interpreted": previous.interpreted,
                "corrected": request.correction}[request.source]
        if text is None:
            self._reject("question_unavailable", "This question text is unavailable for regeneration.", request_id)
            return
        earlier = tuple(event for event in self._context.snapshot()
                        if event.timestamp_ms <= previous.original.timestamp_ms and event.segment_id not in previous.segments)
        provenance = GenerationProvenance(request.generation_id, request.source, text)
        if self.request((*earlier, previous.original), request_id=request_id, segment_ids=previous.segments,
                        provenance=provenance, part=previous.part):
            self._regeneration_requests.add(request_id)

    def _reject(self, code: str, message: str, request_id: str | None) -> None:
        if isinstance(self._output, JsonSessionOutput):
            self._output.emit(Error(code, message), request_id=request_id)
        else:
            self._output.diagnostic(f"[live] {message}")

    def cancel(self, request_id: str | None = None, *, stopping: bool = False) -> bool:
        task, generation = self._task, self._generation
        if task is None or task.done() or generation is None or generation.cancellation is not None:
            return False
        generation.cancellation = AnswerCancelled("session_stopped" if stopping else "requested", request_id)
        # A task cancelled before its first step never runs its cleanup or emits a terminal event.
        if generation.entered:
            task.cancel()
        return True

    def stop(self) -> None:
        if not self._stopping:
            self._stopping = True
            self.cancel(stopping=True)

    async def close(self) -> None:
        self.stop()
        if self._task is not None:
            with suppress(asyncio.CancelledError):
                await self._task
        if self._inspection_tasks:
            await asyncio.gather(*self._inspection_tasks, return_exceptions=True)

    def _queue_inspection(self, generation: Generation, inspector: GenerationInspection) -> None:
        task = asyncio.create_task(self._publish_inspection(generation, inspector))
        self._inspection_tasks.add(task)
        task.add_done_callback(self._inspection_tasks.discard)

    def _emit(self, generation: Generation, payload: Payload, *, with_segment: bool = False) -> None:
        self._output.emit(
            payload, request_id=generation.request_id, generation_id=generation.id,
            segment_id=generation.segment_id if with_segment else None,
        )

    async def _publish_inspection(self, generation: Generation, inspector: GenerationInspection) -> None:
        try:
            data = await asyncio.to_thread(inspector.to_json)
            if len(data.encode("utf-8")) > 1_048_576:
                self._emit(generation, AnswerInspection(0, True, unavailable=True))
                return
        except (ValueError, TypeError, UnicodeError):
            self._emit(generation, AnswerInspection(0, True, unavailable=True))
            return
        # The answer is already terminal. Bound each IPC write and give capture
        # and a subsequent user request a chance to run between fragments.
        for index, start in enumerate(range(0, len(data), 4096)):
            self._emit(generation, AnswerInspection(index, start + 4096 >= len(data), data[start:start + 4096]))
            await asyncio.sleep(0)

    async def _generate(self, snapshot: Snapshot, metrics: StreamMetrics, generation: Generation) -> None:
        generation.entered = True
        inspector = metrics.inspector
        if generation.cancellation is not None:
            self._emit(generation, generation.cancellation)
            if inspector is not None:
                inspector.status = "cancelled"
                self._queue_inspection(generation, inspector)
            return

        legacy = self._snapshot_stream is None and self._pipeline_stream is None
        try:
            if self._pipeline_stream is not None:
                def publish(payload: Payload) -> None:
                    normalized = isinstance(payload, QuestionNormalized)
                    if normalized:
                        question = self._questions.get(generation.id)
                        if question is not None and metrics.fixed_question is None:
                            question.interpreted = payload.text
                        if self._configuration is not None and self._configuration.provider in CLOUD_PROVIDERS:
                            current = self._recent_cloud_question
                            stamp = snapshot[-1].timestamp_ms
                            if current is None or stamp >= current[0]:
                                segments = question.segments if question else (generation.segment_id,)
                                self._recent_cloud_question = (stamp, segments, payload.text, generation.id, None)
                    self._emit(generation, payload, with_segment=normalized)

                stream = self._pipeline_stream(snapshot, metrics, publish)
            elif self._snapshot_stream is not None:
                stream = self._snapshot_stream(snapshot, metrics)
            else:
                assert self._stream is not None
                transcript = "\n".join(f"[{event.type}] {event.text.strip()}" for event in snapshot)
                stream = self._stream(transcript, metrics)
            answer: list[str] = []
            async with aclosing(stream) as pieces:
                async for piece in pieces:
                    if legacy and piece.strip():
                        metrics.mark("visible")
                    answer.append(piece)
                    self._emit(generation, AnswerDelta(piece))
        except asyncio.CancelledError:
            if inspector is not None:
                inspector.status = "cancelled"
            self._emit(generation, generation.cancellation or AnswerCancelled("session_stopped"))
            raise
        except Exception as error:
            if inspector is not None:
                inspector.status = "failed"
            if isinstance(self._output, JsonSessionOutput):
                code, message, detail = describe_failure(error)
                self._output.diagnostic(f"[live] {code} ({detail})")
                self._emit(generation, Error(code, message))
            elif isinstance(error, (LLMError, OSError, ValueError)):
                message = error.message if isinstance(error, LLMError) else str(error)
                self._output.diagnostic(f"[error] {message}")
                if isinstance(error, LLMError) and error.hint:
                    self._output.diagnostic(f"[hint] {error.hint}")
            else:
                raise
        else:
            if legacy:
                metrics.mark("total")
                self._output.diagnostic(f"[timing] {metrics.summary()}")
            if inspector is not None:
                inspector.status = "completed"
            recent = self._recent_cloud_question
            if recent is not None and recent[3] == generation.id:
                # Only a completed answer of this same generation can resolve a later follow-up.
                self._recent_cloud_question = (*recent[:4], "".join(answer).strip() or None)
            self._emit(generation, AnswerCompleted())
        finally:
            if inspector is not None:
                self._queue_inspection(generation, inspector)


async def run_live_session(
    source: TranscriptionSource,
    stream: TranscriptStream | None,
    stdin_fd: int,
    *, snapshot_stream: SnapshotStream | None = None, terminal: LiveTerminal | None = None,
    detector: QuestionDetector | None = None, protocol: JsonSessionOutput | None = None,
    open_pipeline: Callable[[Callable[[str], None] | None], AbstractAsyncContextManager[SessionPipeline]] | None = None,
    validate_audio: Callable[[], Awaitable[AudioSourceInfo]] | None = None,
) -> int:
    context = ConversationContextManager()
    terminal = terminal or LiveTerminal()
    output = protocol if protocol is not None else TerminalSessionOutput(terminal)
    loop = asyncio.get_running_loop()
    command_lines = CommandLines() if protocol is not None else None
    start_gate = asyncio.Event()
    start_id: str | None = None
    stop_id: str | None = None
    stop_reason: StopReason | None = None
    trigger: GenerationTrigger | None = None
    validating: asyncio.Task[AudioSourceInfo] | None = None
    capturing = False
    pending_input = b""
    input_error: OSError | None = None
    silence_timer: asyncio.TimerHandle | None = None
    waiting_questions: list[DetectedQuestion] = []
    exit_code = 0

    def cancel_timer() -> None:
        nonlocal silence_timer
        if silence_timer is not None:
            silence_timer.cancel()
            silence_timer = None

    def stop(reason: StopReason) -> None:
        nonlocal stop_reason
        if stop_reason is not None:
            return
        stop_reason = reason
        cancel_timer()
        loop.remove_reader(stdin_fd)
        start_gate.set()
        if validating is not None:
            validating.cancel()
        if trigger is not None:
            trigger.stop()
        if capturing:
            source.request_stop()

    def submit_waiting_question() -> None:
        if stop_reason is not None or trigger is None or trigger.active or not waiting_questions:
            return
        question = waiting_questions.pop(0)
        trigger.request(question.snapshot(context.snapshot()), origin="automatic",
                        segment_ids=tuple(event.segment_id for event in question.segments), classification=question.kind,
                        part=question.part)

    def handle_decision(decision: QuestionDecision) -> None:
        assert trigger is not None
        question = decision.question
        if question is None:
            output.diagnostic(f"[question] rejected | {decision.reason}")
            return
        replaced = tuple(dict.fromkeys(event.segment_id for pending in waiting_questions for event in pending.segments))
        questions = question.logical_questions()
        waiting_questions.clear()
        session_id = output.session_id if isinstance(output, JsonSessionOutput) else None
        for item in questions:
            segment_ids = tuple(event.segment_id for event in item.segments)
            output.emit(
                QuestionDetected(
                    item.original, item.kind, decision.reason, segment_ids, trigger.active, replaced,
                    question_id=_live_question_id(session_id, segment_ids[0], item.part) if session_id is not None else None,
                    timestamp_ms=item.segments[0].timestamp_ms,
                ),
                segment_id=segment_ids[0],
            )
            replaced = ()
            waiting_questions.append(item)
            submit_waiting_question()

    def on_silence() -> None:
        assert detector is not None
        if stop_reason is not None:
            return
        if (decision := detector.on_silence(loop.time())) is not None:
            handle_decision(decision)
        schedule_silence()

    def schedule_silence() -> None:
        nonlocal silence_timer
        cancel_timer()
        assert detector is not None
        if detector.deadline is not None:
            silence_timer = loop.call_at(detector.deadline, on_silence)

    def request_manually(request_id: str | None = None) -> None:
        assert trigger is not None
        snapshot = context.snapshot()
        question = detector.pending_question(loop.time()) if detector is not None else None
        waiting_question = waiting_questions[0] if waiting_questions else None
        if (
            waiting_question is not None
            and (question is None or question.segments[0].timestamp_ms < waiting_question.segments[0].timestamp_ms)
        ):
            question = waiting_question
        question = question or contextual_manual_question(snapshot)
        segment_ids = ()
        if question is not None:
            snapshot = question.snapshot(snapshot)
            segment_ids = tuple(event.segment_id for event in question.segments)
        if trigger.request(snapshot, request_id=request_id, segment_ids=segment_ids,
                           classification=question.kind if question is not None else None,
                           part=question.part if question is not None else 0) and detector is not None:
            detector.mark_submitted(snapshot, loop.time())
            if waiting_question is not None and question == waiting_question:
                waiting_questions.pop(0)
            else:
                waiting_questions.clear()
            schedule_silence()

    def dispatch(command: Command) -> None:
        nonlocal start_id, stop_id
        request_id = command.request_id
        if command.type is CommandType.START and start_id is None:
            start_id = request_id
            output.emit(SessionStarting(), request_id=request_id)
            start_gate.set()
        elif command.type is CommandType.STOP:
            stop_id = request_id
            stop("requested")
        elif trigger is None or command.type is CommandType.START:
            output.emit(Error("invalid_state", "Command is unavailable in the current session state."), request_id=request_id)
        elif command.type is CommandType.REQUEST:
            request_manually(request_id)
        elif command.type is CommandType.REGENERATE:
            assert command.regeneration is not None
            trigger.regenerate(command.regeneration, request_id)
        elif not trigger.cancel(request_id):
            output.emit(Error("no_active_answer", "There is no suggestion to cancel."), request_id=request_id)

    def on_input() -> None:
        nonlocal pending_input, input_error
        if stop_reason is not None:
            return
        try:
            data = os.read(stdin_fd, 4096)
        except OSError as error:
            input_error = error
            stop("error")
            return
        if not data:
            if command_lines is not None and (error := command_lines.finish()) is not None:
                output.emit(Error(error.code, str(error)))
            stop("eof")
            return
        if command_lines is not None:
            for item in command_lines.feed(data):
                if isinstance(item, CommandError):
                    output.emit(Error(item.code, str(item)), request_id=item.request_id)
                else:
                    dispatch(item)
                if stop_reason is not None:
                    break
            return
        lines = (pending_input + data).split(b"\n")
        pending_input = lines.pop()
        assert trigger is not None
        for line in lines:
            command = line.strip()
            if not command:
                request_manually()
            elif command.lower() == b"/cancel":
                if trigger.cancel():
                    output.diagnostic("[live] Cancelling the suggestion. Capture continues.")
                else:
                    output.diagnostic("[live] No suggestion to cancel.")

    loop.add_signal_handler(signal.SIGINT, lambda: stop("interrupted"))
    if protocol is not None:
        protocol.on_disconnect = lambda: stop("eof")
    try:
        try:
            async with AsyncExitStack() as resources:
                if protocol is not None:
                    loop.add_reader(stdin_fd, on_input)
                    output.emit(SessionReady())
                    await start_gate.wait()
                pipeline = None
                audio_source = None
                if stop_reason is None and validate_audio is not None:
                    validating = asyncio.create_task(validate_audio())
                    try:
                        audio_source = await validating
                    except asyncio.CancelledError:
                        if stop_reason is None:
                            raise
                    finally:
                        validating = None
                if stop_reason is None and open_pipeline is not None:
                    reporter = None if protocol is not None else output.diagnostic
                    if reporter is not None:
                        reporter("[live] Preparing the model, tokenizer, and session retrieval.")
                    pipeline = await resources.enter_async_context(open_pipeline(reporter))
                if stop_reason is None:
                    trigger = GenerationTrigger(
                        context, stream, terminal, snapshot_stream=snapshot_stream, output=output,
                        pipeline_stream=pipeline.stream if pipeline is not None else None,
                        on_idle=submit_waiting_question if detector is not None else None,
                        inspection=pipeline.inspection if pipeline is not None else None,
                        configuration=pipeline.configuration if pipeline is not None else None,
                    )
                    resources.push_async_callback(trigger.close)
                    if pipeline is not None or protocol is not None:
                        output.emit(SessionStarted(
                            pipeline.profile if pipeline else "", pipeline.model if pipeline else "",
                            pipeline.strategy if pipeline else "", detector is not None, audio_source,
                            interview_type=pipeline.configuration.interview_type if pipeline and pipeline.configuration else None,
                        ), request_id=start_id)
                    if protocol is None:
                        loop.add_reader(stdin_fd, on_input)
                        label = audio_source.name if audio_source is not None and audio_source.id != "system" else "system audio"
                        output.diagnostic(f"[live] Transcribing {label}. Enter requests a suggestion. /cancel cancels it. Ctrl+C stops the session.")
                    if detector is not None:
                        output.diagnostic(f"[live] Automatic question detection enabled | silence {detector.silence * 1000:g} ms")
                    capturing = True
                    try:
                        async with aclosing(source.events()) as events:
                            async for event in events:
                                if not context.apply(event):
                                    continue
                                output.emit(Transcript(event.text, event.timestamp_ms, event.type == "final"),
                                            segment_id=event.segment_id)
                                if detector is not None and stop_reason is None:
                                    for decision in detector.observe(event, loop.time()):
                                        handle_decision(decision)
                                    schedule_silence()
                    finally:
                        capturing = False
                        stop("source_ended")
                if input_error is not None:
                    raise input_error
        except Exception as error:
            if protocol is None:
                raise
            if input_error is not None:
                failure = Error("stdin_error", "The backend could not read commands.", fatal=True)
            elif isinstance(error, AudioCaptureError):
                failure = Error(error.code, str(error), fatal=True)
            elif isinstance(error, LLMError):
                code, message, _ = describe_failure(error)
                failure = Error(code, message, fatal=True)
            elif trigger is None:
                failure = Error("startup_failed", "The backend could not start the live session.", fatal=True)
            elif isinstance(error, TranscriptionError):
                failure = Error("transcription_failed", "System audio transcription failed.", fatal=True)
            else:
                failure = Error("session_failed", "The live session encountered an unexpected error.", fatal=True)
            output.diagnostic(f"[live] {failure.code} ({type(error).__name__})")
            output.emit(failure, request_id=start_id if trigger is None else None)
            stop_reason = "error"
            exit_code = 1
    finally:
        cancel_timer()
        loop.remove_reader(stdin_fd)
        loop.remove_signal_handler(signal.SIGINT)
        if protocol is not None:
            protocol.on_disconnect = None
            output.emit(SessionStopped(stop_reason or "interrupted"), request_id=stop_id)
    if protocol is None and trigger is None and stop_reason == "interrupted":
        return 130
    return exit_code


async def _run_in_worker[T](pool: ThreadPoolExecutor, work: Callable[[], T]) -> T:
    future = asyncio.get_running_loop().run_in_executor(pool, work)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # A synchronous tokenizer or retrieval call can still be using session resources.
        with suppress(Exception):
            await asyncio.shield(future)
        raise


def _read_openai_key(fd: int) -> str:
    # Read only the credential line. Live commands continue on the same pipe.
    raw = bytearray()
    for _ in range(4097):
        byte = os.read(fd, 1)
        if byte == b"\n":
            return raw.decode("ascii")
        if not byte or not 33 <= byte[0] <= 126:
            break
        raw.extend(byte)
    raise OpenAIError("authentication_failed")


def run_live(args: list[str]) -> int:
    from .question_understanding import DEFAULT_VOCABULARY
    from .rag.answer import answer_strategy
    from .rag.live_answer import LiveAnswerTiming, open_live_answer_session, stream_live_answer
    from .rag.retrieval import DEFAULT_TOP_K

    parser = argparse.ArgumentParser(prog="interview-copilot live")
    parser.add_argument("--language", default="en-US", help="speech model locale (default: en-US)")
    parser.add_argument(
        "--swift-binary",
        type=Path,
        default=Path("swift-capture/.build/debug/swift-capture"),
        help="path to the built Swift CLI (default: swift-capture/.build/debug/swift-capture)",
    )
    parser.add_argument("--profile", choices=("mobile", "ai", "hybrid"), default="hybrid",
                        help="interview profile (default: hybrid)")
    parser.add_argument("--strategy", choices=("bm25", "semantic", "hybrid"),
                        help="override the retrieval strategy for the selected profile")
    parser.add_argument("--candidate", type=Path, help="local TOML file of confirmed professional records")
    parser.add_argument("--job-description", type=Path, help="local file used to prioritize professional records")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K,
                        help=f"maximum evidence chunks and retrieval candidates per query (default: {DEFAULT_TOP_K})")
    add_presentation_arguments(parser)
    add_cloud_arguments(parser)
    # One private credential line for the cloud provider; an empty line lets Claude use `ant auth login`.
    parser.add_argument("--openai-key-stdin", "--cloud-key-stdin", dest="openai_key_stdin", action="store_true",
                        help=argparse.SUPPRESS)
    parser.add_argument("--no-rag", action="store_true", help="skip technical retrieval while keeping the profile")
    parser.add_argument("--vocabulary-dir", type=Path, default=DEFAULT_VOCABULARY,
                        help="directory with the mobile, ai and shared vocabulary files")
    parser.add_argument("--no-normalization", action="store_true", help="use the original transcription verbatim")
    parser.add_argument("--auto-question", action=argparse.BooleanOptionalAction, default=False,
                        help="enable experimental automatic question detection (default: manual)")
    parser.add_argument("--question-silence-ms", type=float, default=DEFAULT_QUESTION_SILENCE_MS,
                        help=f"quiet time to confirm complete wording (default: {DEFAULT_QUESTION_SILENCE_MS} ms)")
    parser.add_argument("--json", action="store_true", help="use the versioned JSON Lines session protocol")
    parser.add_argument("--inspect-answers", action="store_true",
                        help="include private Answer Inspector events in the JSON stream for this session")
    parser.add_argument("--audio-source", default="system", help="system or an ID from swift-capture list-audio-sources")
    with redirect_stdout(sys.stderr) if "--json" in args else nullcontext():
        options = parser.parse_args(args)
    if options.inspect_answers and not options.json:
        parser.error("--inspect-answers requires --json")
    if options.top_k < 1:
        parser.error("--top-k must be positive")
    if not math.isfinite(options.question_silence_ms) or options.question_silence_ms <= 0:
        parser.error("--question-silence-ms must be positive and finite")
    if not options.audio_source.strip():
        parser.error("--audio-source must not be empty")
    sharing = CloudSharing.from_args(options)
    source = SwiftTranscriptionSource(options.swift_binary, options.language, audio_source=options.audio_source)
    detector = QuestionDetector(options.question_silence_ms) if options.auto_question else None
    protocol = JsonSessionOutput(sys.stdout, sys.stderr) if options.json else None

    async def session(pool: ThreadPoolExecutor) -> int:
        @asynccontextmanager
        async def open_pipeline(report: Callable[[str], None] | None):
            resources = ExitStack()
            try:
                def prepare_session():
                    settings = Settings.from_env()
                    return resources.enter_context(open_live_answer_session(
                        Path("knowledge"), settings, profile=options.profile, strategy=options.strategy,
                        top_k=options.top_k, no_rag=options.no_rag, candidate_path=options.candidate,
                        job_path=options.job_description, vocabulary_dir=options.vocabulary_dir,
                        normalize=not options.no_normalization, style=options.answer_style,
                        english_level=EnglishLevel(options.english_level), technical_depth=options.technical_depth,
                        interview_type=options.interview_type, sharing=sharing,
                    ))

                state = await _run_in_worker(pool, prepare_session)
                client = (cloud_provider(state.settings, sharing, api_key=credential) if state.settings.uses_cloud
                          else LLMClient(state.settings, context_window=state.runtime.context_window))

                async def stream(snapshot: Snapshot, request: StreamMetrics, emit: Callable[[Payload], None]):
                    prepared = await _run_in_worker(pool, lambda: state.prepare(snapshot, inspector=request.inspector,
                                                                               fixed_question=request.fixed_question,
                                                                               recent_question=request.recent_question,
                                                                               recent_answer=request.recent_answer))
                    if protocol is not None or state.settings.uses_cloud:
                        emit(QuestionNormalized(prepared.question, prepared.intent_kinds))
                    technical = prepared.prompt.technical
                    professional = prepared.prompt.professional
                    used = {entry.chunk.id for entry in technical.entries} if technical else set()
                    sources = tuple(
                        TechnicalSource(hit.chunk.id, hit.chunk.title, hit.chunk.section, hit.chunk.category,
                                        hit.chunk.id in used)
                        for hit in prepared.retrieval.hits
                    )
                    emit(Retrieval(
                        prepared.retrieval.strategy, bool(prepared.retrieval.fallback_reason),
                        len(prepared.retrieval.hits), len(technical.entries) if technical else 0,
                        professional.retrieved if professional else 0, professional.used if professional else 0,
                        sources,
                    ))
                    if protocol is not None and prepared.retrieval.fallback_reason:
                        protocol.diagnostic("[live] Technical retrieval used a fallback or was unavailable.")
                    if protocol is not None and prepared.prompt.runtime.fallback_reason:
                        protocol.diagnostic("[live] Exact token counting was unavailable.")

                    def timing(values: LiveAnswerTiming) -> None:
                        emit(AnswerMetrics(
                            prepared.technical_ms, prepared.professional_ms, prepared.context_ms, values.first_visible_ms,
                            values.generation_ms, values.end_to_end_ms, prepared.understanding_ms, values.cited_source_ids, values.cloud,
                        ))

                    async with aclosing(stream_live_answer(
                        prepared, client, request.started_at, report, on_timing=timing, inspector=request.inspector,
                    )) as answer:
                        async for piece in answer:
                            yield piece

                try:
                    technique = "disabled" if options.no_rag else answer_strategy(options.profile, options.strategy)
                    inspection = InspectionSettings(options.profile, options.answer_style.value, technique,
                                                    state.settings.api_key) if options.inspect_answers else None
                    configuration = GenerationConfiguration(options.profile, state.settings.model, options.answer_style.value,
                                                            options.english_level, options.technical_depth.value,
                                                            options.interview_type.value,
                                                            state.settings.generation_provider if state.settings.uses_cloud else None)
                    yield SessionPipeline(options.profile, state.settings.model, technique, stream, inspection, configuration)
                finally:
                    await client.aclose()
            finally:
                await _run_in_worker(pool, resources.close)

        return await run_live_session(source, None, sys.stdin.fileno(), detector=detector, protocol=protocol,
                                      open_pipeline=open_pipeline, validate_audio=source.validate_audio_source)

    try:
        with redirect_stdout(sys.stderr) if options.json else nullcontext():
            credential = _read_openai_key(sys.stdin.fileno()) if options.openai_key_stdin else None
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-rag") as pool:
                return asyncio.run(session(pool))
    except (OSError, ValueError, TranscriptionError, LLMError) as error:
        print(f"[error] {error}" if protocol is None else "[error] Live session could not be initialized.",
              file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
