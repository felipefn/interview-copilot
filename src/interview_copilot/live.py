"""Live system transcription and manually triggered interview suggestions."""

from __future__ import annotations

import argparse
import asyncio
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
    """Takes a snapshot on Enter and allows only one active suggestion."""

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

    def request(self) -> bool:
        if self._stopping:
            return False
        if self._task is not None and not self._task.done():
            self._terminal.line("[live] A suggestion is already in progress.")
            return False
        metrics = StreamMetrics()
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
) -> None:
    context = ConversationContextManager()
    terminal = terminal or LiveTerminal()
    trigger = GenerationTrigger(context, stream, terminal, snapshot_stream=snapshot_stream)
    loop = asyncio.get_running_loop()
    pending_input = b""
    stopping = False
    input_error = None

    def stop() -> None:
        nonlocal stopping
        if stopping:
            return
        stopping = True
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
                trigger.request()
            elif command.lower() == b"/cancel":
                if trigger.cancel():
                    terminal.line("[live] Cancelling the suggestion. Capture continues.")
                else:
                    terminal.line("[live] No suggestion to cancel.")

    loop.add_signal_handler(signal.SIGINT, stop)
    try:
        loop.add_reader(stdin_fd, on_input)
        terminal.line("[live] Transcribing system audio. Enter requests a suggestion. /cancel cancels it. Ctrl+C stops the session.")
        async with aclosing(source.events()) as events:
            async for event in events:
                if context.apply(event) and event.type == "final" and event.text.strip():
                    terminal.line(f"[final] {event.text}")
        if input_error is not None:
            raise input_error
    finally:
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
    options = parser.parse_args(args)
    if options.top_k < 1:
        parser.error("--top-k must be positive")
    source = SwiftTranscriptionSource(options.swift_binary, options.language)

    async def session(pool: ThreadPoolExecutor) -> None:
        terminal = LiveTerminal()
        resources = ExitStack()
        try:
            terminal.line("[live] Preparing the model, tokenizer, and session retrieval.")
            state = await _run_in_worker(pool, lambda: resources.enter_context(open_live_answer_session(
                Path("knowledge"), Settings.from_env(), profile=options.profile, strategy=options.strategy,
                top_k=options.top_k, no_rag=options.no_rag, candidate_path=options.candidate, job_path=options.job_description,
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
                await run_live_session(source, None, sys.stdin.fileno(), snapshot_stream=stream, terminal=terminal)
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
