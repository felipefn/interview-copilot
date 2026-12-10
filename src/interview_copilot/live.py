"""Live system transcription and interview suggestions."""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import signal
import sys
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, aclosing, suppress
from pathlib import Path

from .config import Settings
from .conversation import ConversationContextManager
from .llm.client import LLMClient, LLMError
from .llm.streaming import StreamMetrics
from .question_detection import DEFAULT_QUESTION_SILENCE_MS, DetectedQuestion, QuestionDecision, QuestionDetector
from .transcription.source import SwiftTranscriptionSource, TranscriptionError, TranscriptionEvent, TranscriptionSource

type TranscriptStream = Callable[[str, StreamMetrics], AsyncGenerator[str, None]]
type SnapshotStream = Callable[[tuple[TranscriptionEvent, ...], StreamMetrics], AsyncGenerator[str, None]]


class LiveTerminal:
    def __init__(self) -> None:
        self._suggestion_open = False

    def line(self, message: str) -> None:
        self.end_suggestion()
        print(message, flush=True)

    def piece(self, text: str) -> None:
        if not self._suggestion_open:
            print("[suggestion] ", end="")
            self._suggestion_open = True
        print(text, end="", flush=True)

    def end_suggestion(self) -> None:
        if self._suggestion_open:
            print(flush=True)
            self._suggestion_open = False


class GenerationTrigger:
    """Starts a suggestion from a transcript snapshot and serializes generation."""

    def __init__(
        self,
        context: ConversationContextManager,
        stream: TranscriptStream | None,
        terminal: LiveTerminal,
        *, snapshot_stream: SnapshotStream | None = None,
    ) -> None:
        self._context = context
        self._stream = stream
        self._snapshot_stream = snapshot_stream
        self._terminal = terminal
        self._task: asyncio.Task[None] | None = None
        self._stopping = False

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def request(self, snapshot: tuple[TranscriptionEvent, ...] | None = None) -> bool:
        if self._stopping:
            return False
        if self.active:
            self._terminal.line("[live] A suggestion is already in progress.")
            return False
        metrics = StreamMetrics()
        if snapshot is None:
            snapshot = self._context.snapshot()
        if not snapshot:
            self._terminal.line("[live] Waiting for recent speech.")
            return False

        if self._snapshot_stream is not None:
            self._task = asyncio.create_task(self._generate(self._snapshot_stream(snapshot, metrics), None))
        else:
            assert self._stream is not None
            transcript = "\n".join(f"[{event.type}] {event.text.strip()}" for event in snapshot)
            self._task = asyncio.create_task(self._generate(self._stream(transcript, metrics), metrics))
        return True

    def cancel(self) -> bool:
        task = self._task
        if task is None or task.done() or task.cancelling():
            return False
        task.cancel()
        return True

    def stop(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self.cancel()

    async def close(self) -> None:
        self.stop()
        if self._task is not None:
            with suppress(asyncio.CancelledError):
                await self._task

    async def _generate(self, stream: AsyncGenerator[str, None], metrics: StreamMetrics | None) -> None:
        try:
            async with aclosing(stream) as pieces:
                async for piece in pieces:
                    if metrics is not None and piece.strip():
                        metrics.mark("visible")
                    self._terminal.piece(piece)
        except LLMError as error:
            self._terminal.line(f"[error] {error.message}")
            if error.hint:
                self._terminal.line(f"[hint] {error.hint}")
        except (OSError, ValueError) as error:
            self._terminal.line(f"[error] {error}")
        else:
            if metrics is not None:
                metrics.mark("total")
                self._terminal.line(f"[timing] {metrics.summary()}")
        finally:
            self._terminal.end_suggestion()


async def run_live_session(
    source: TranscriptionSource,
    stream: TranscriptStream | None,
    stdin_fd: int,
    *, snapshot_stream: SnapshotStream | None = None, terminal: LiveTerminal | None = None,
    detector: QuestionDetector | None = None,
) -> None:
    context = ConversationContextManager()
    terminal = terminal or LiveTerminal()
    trigger = GenerationTrigger(context, stream, terminal, snapshot_stream=snapshot_stream)
    loop = asyncio.get_running_loop()
    pending_input = b""
    stopping = False
    input_error = None
    silence_timer: asyncio.TimerHandle | None = None
    waiting_question: tuple[DetectedQuestion, float] | None = None

    def cancel_timer() -> None:
        nonlocal silence_timer
        if silence_timer is not None:
            silence_timer.cancel()
            silence_timer = None

    def handle_decision(decision: QuestionDecision) -> None:
        nonlocal waiting_question
        question = decision.question
        if question is None:
            terminal.line(f"[question] rejected | {decision.reason}")
            return
        terminal.line(f"[question] detected | {question.kind} | {decision.reason} | {question.original!r}")
        if trigger.active:
            waiting_question = (question, loop.time())
            terminal.line("[question] Generation active. Press Enter after it ends to request this question.")
        else:
            waiting_question = None
            trigger.request(question.snapshot(context.snapshot()))

    def on_silence() -> None:
        assert detector is not None
        if stopping:
            return
        decision = detector.on_silence(loop.time())
        if decision is not None:
            handle_decision(decision)
        schedule_silence()

    def schedule_silence() -> None:
        nonlocal silence_timer
        cancel_timer()
        assert detector is not None
        if detector.deadline is not None:
            silence_timer = loop.call_at(detector.deadline, on_silence)

    def request_manually() -> None:
        nonlocal waiting_question
        if detector is None:
            trigger.request()
            return
        snapshot = context.snapshot()
        question = detector.pending_question(loop.time())
        if (
            waiting_question is not None and loop.time() - waiting_question[1] <= context.WINDOW_SECONDS
            and (question is None or question.segments[0].timestamp_ms < waiting_question[0].segments[0].timestamp_ms)
        ):
            question = waiting_question[0]
        if question is not None:
            snapshot = question.snapshot(snapshot)
        if trigger.request(snapshot):
            detector.mark_submitted(snapshot)
            waiting_question = None
            schedule_silence()

    def stop() -> None:
        nonlocal stopping
        if stopping:
            return
        stopping = True
        cancel_timer()
        loop.remove_reader(stdin_fd)
        trigger.stop()
        source.request_stop()

    def on_input() -> None:
        nonlocal pending_input, input_error
        if stopping:
            return
        try:
            data = os.read(stdin_fd, 4096)
        except OSError as error:
            input_error = error
            stop()
            return
        if not data:
            stop()
            return
        lines = (pending_input + data).split(b"\n")
        pending_input = lines.pop()
        for line in lines:
            command = line.strip()
            if not command:
                request_manually()
            elif command.lower() == b"/cancel":
                if trigger.cancel():
                    terminal.line("[live] Cancelling the suggestion. Capture continues.")
                else:
                    terminal.line("[live] No suggestion to cancel.")

    loop.add_signal_handler(signal.SIGINT, stop)
    try:
        loop.add_reader(stdin_fd, on_input)
        terminal.line("[live] Transcribing system audio. Enter requests a suggestion. /cancel cancels it. Ctrl+C stops the session.")
        if detector is not None:
            terminal.line(f"[live] Automatic question detection enabled | silence {detector.silence * 1000:g} ms")
        async with aclosing(source.events()) as events:
            async for event in events:
                if not context.apply(event):
                    continue
                if event.type == "final" and event.text.strip():
                    terminal.line(f"[final] {event.text}")
                if detector is not None and not stopping:
                    for decision in detector.observe(event, loop.time()):
                        handle_decision(decision)
                    schedule_silence()
        if input_error is not None:
            raise input_error
    finally:
        cancel_timer()
        loop.remove_reader(stdin_fd)
        try:
            await trigger.close()
        finally:
            loop.remove_signal_handler(signal.SIGINT)


async def _run_in_worker[T](pool: ThreadPoolExecutor, work: Callable[[], T]) -> T:
    future = asyncio.get_running_loop().run_in_executor(pool, work)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # A synchronous tokenizer or retrieval call can still be using session resources.
        with suppress(Exception):
            await asyncio.shield(future)
        raise


def run_live(args: list[str]) -> int:
    from .question_understanding import DEFAULT_VOCABULARY
    from .rag.answer import answer_strategy
    from .rag.live_answer import open_live_answer_session, stream_live_answer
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
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help=f"maximum retrieved chunks (default: {DEFAULT_TOP_K})")
    parser.add_argument("--no-rag", action="store_true", help="skip technical retrieval while keeping the profile")
    parser.add_argument("--vocabulary-dir", type=Path, default=DEFAULT_VOCABULARY,
                        help="directory with the mobile, ai and shared vocabulary files")
    parser.add_argument("--no-normalization", action="store_true", help="use the original transcription verbatim")
    parser.add_argument("--auto-question", action=argparse.BooleanOptionalAction, default=False,
                        help="enable experimental automatic question detection (default: manual)")
    parser.add_argument("--question-silence-ms", type=float, default=DEFAULT_QUESTION_SILENCE_MS,
                        help=f"quiet time to confirm complete wording (default: {DEFAULT_QUESTION_SILENCE_MS} ms)")
    options = parser.parse_args(args)
    if options.top_k < 1:
        parser.error("--top-k must be positive")
    if not math.isfinite(options.question_silence_ms) or options.question_silence_ms <= 0:
        parser.error("--question-silence-ms must be positive and finite")
    source = SwiftTranscriptionSource(options.swift_binary, options.language)
    detector = QuestionDetector(options.question_silence_ms) if options.auto_question else None

    async def session(pool: ThreadPoolExecutor) -> None:
        terminal = LiveTerminal()
        resources = ExitStack()
        try:
            terminal.line("[live] Preparing the model, tokenizer, and session retrieval.")
            state = await _run_in_worker(pool, lambda: resources.enter_context(open_live_answer_session(
                Path("knowledge"), Settings.from_env(), profile=options.profile, strategy=options.strategy,
                top_k=options.top_k, no_rag=options.no_rag, candidate_path=options.candidate, job_path=options.job_description,
                vocabulary_dir=options.vocabulary_dir, normalize=not options.no_normalization,
            )))
            client = LLMClient(state.settings)

            async def stream(snapshot: tuple[TranscriptionEvent, ...], request: StreamMetrics) -> AsyncGenerator[str, None]:
                prepared = await _run_in_worker(pool, lambda: state.prepare(snapshot))
                async with aclosing(stream_live_answer(prepared, client, request.started_at, terminal.line)) as output:
                    async for piece in output:
                        yield piece

            technique = "disabled" if options.no_rag else answer_strategy(options.profile, options.strategy)
            terminal.line(f"[live] Profile {options.profile} | Model {state.settings.model} | Technical retrieval {technique}")
            try:
                await run_live_session(source, None, sys.stdin.fileno(), snapshot_stream=stream, terminal=terminal,
                                       detector=detector)
            finally:
                await client.aclose()
        finally:
            await _run_in_worker(pool, resources.close)

    try:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-rag") as pool:
            asyncio.run(session(pool))
    except (OSError, ValueError, TranscriptionError, LLMError) as error:
        print(f"[error] {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
