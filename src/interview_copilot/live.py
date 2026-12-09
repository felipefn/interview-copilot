"""Live system transcription and manually triggered interview suggestions."""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing, suppress
from pathlib import Path

from .config import Settings
from .conversation import ConversationContextManager
from .llm.client import LLMClient, LLMError
from .llm.streaming import StreamMetrics
from .transcription.source import SwiftTranscriptionSource, TranscriptionError, TranscriptionSource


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
        stream: Callable[[str, StreamMetrics], AsyncGenerator[str, None]],
        terminal: LiveTerminal,
    ) -> None:
        self._context = context
        self._stream = stream
        self._terminal = terminal
        self._task: asyncio.Task[None] | None = None
        self._stopping = False

    def request(self) -> bool:
        if self._stopping:
            return False
        if self._task is not None and not self._task.done():
            self._terminal.line("[live] A suggestion is already in progress.")
            return False
        snapshot = self._context.snapshot()
        if not snapshot:
            self._terminal.line("[live] Waiting for recent speech.")
            return False

        transcript = "\n".join(f"[{event.type}] {event.text.strip()}" for event in snapshot)
        self._task = asyncio.create_task(self._generate(transcript, StreamMetrics()))
        return True

    def stop(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        if self._task is not None and not self._task.done():
            self._task.cancel()

    async def close(self) -> None:
        self.stop()
        if self._task is not None:
            with suppress(asyncio.CancelledError):
                await self._task

    async def _generate(self, transcript: str, metrics: StreamMetrics) -> None:
        try:
            async with aclosing(self._stream(transcript, metrics)) as pieces:
                async for piece in pieces:
                    if piece.strip():
                        metrics.mark("visible")
                    self._terminal.piece(piece)
        except LLMError as error:
            self._terminal.line(f"[error] {error.message}")
            if error.hint:
                self._terminal.line(f"[hint] {error.hint}")
        else:
            metrics.mark("total")
            self._terminal.line(f"[timing] {metrics.summary()}")
        finally:
            self._terminal.end_suggestion()


async def run_live_session(
    source: TranscriptionSource,
    stream: Callable[[str, StreamMetrics], AsyncGenerator[str, None]],
    stdin_fd: int,
) -> None:
    context = ConversationContextManager()
    terminal = LiveTerminal()
    trigger = GenerationTrigger(context, stream, terminal)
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
            if not line.strip():
                trigger.request()

    loop.add_signal_handler(signal.SIGINT, stop)
    try:
        loop.add_reader(stdin_fd, on_input)
        terminal.line("[live] Transcribing system audio. Press Enter for a suggestion or Ctrl+C to stop.")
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


def run_live(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot live")
    parser.add_argument("--language", default="en-US", help="speech model locale (default: en-US)")
    parser.add_argument(
        "--swift-binary",
        type=Path,
        default=Path("swift-capture/.build/debug/swift-capture"),
        help="path to the built Swift CLI (default: swift-capture/.build/debug/swift-capture)",
    )
    options = parser.parse_args(args)
    client = LLMClient(Settings.from_env())
    source = SwiftTranscriptionSource(options.swift_binary, options.language)

    async def session() -> None:
        try:
            await run_live_session(source, client.stream_context_suggestion, sys.stdin.fileno())
        finally:
            await client.aclose()

    try:
        asyncio.run(session())
    except (OSError, TranscriptionError) as error:
        print(f"[error] {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
