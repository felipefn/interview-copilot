"""Streaming transcription events from the Swift system audio CLI."""

from __future__ import annotations

import asyncio
import json
import signal
from collections.abc import AsyncGenerator
from contextlib import aclosing, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol


class TranscriptionError(Exception):
    """The transcription process or its event stream failed."""


@dataclass(frozen=True, slots=True)
class TranscriptionEvent:
    type: Literal["partial", "final"]
    segment_id: str
    text: str
    timestamp_ms: int


def parse_event(line: bytes) -> TranscriptionEvent:
    """Decode one UTF-8 JSON Lines event from Swift's stdout."""
    try:
        value = json.loads(line.decode("utf-8"))
    except UnicodeDecodeError as error:
        raise TranscriptionError("Transcription output is not valid UTF-8.") from error
    except (ValueError, RecursionError) as error:
        raise TranscriptionError("Transcription output is not valid JSON.") from error

    if not isinstance(value, dict):
        raise TranscriptionError("Expected a JSON object for a transcription event.")
    kind = value.get("type")
    segment_id = value.get("segment_id")
    text = value.get("text")
    timestamp_ms = value.get("timestamp_ms")
    if kind not in ("partial", "final"):
        raise TranscriptionError("Transcription event has an invalid type.")
    if not isinstance(segment_id, str) or not segment_id.strip():
        raise TranscriptionError("Transcription event needs a non-empty segment_id.")
    if not isinstance(text, str):
        raise TranscriptionError("Transcription event needs text as a JSON string.")
    if type(timestamp_ms) is not int or timestamp_ms < 0:
        raise TranscriptionError("Transcription event needs a non-negative integer timestamp_ms.")
    try:
        segment_id.encode("utf-8")
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise TranscriptionError("Transcription event contains invalid Unicode.") from error
    return TranscriptionEvent(kind, segment_id, text, timestamp_ms)


class TranscriptSegments:
    """Keeps the most recent text for each segment in the current session."""

    def __init__(self) -> None:
        self._latest: dict[str, TranscriptionEvent] = {}

    def get(self, segment_id: str) -> TranscriptionEvent | None:
        return self._latest.get(segment_id)

    def apply(self, event: TranscriptionEvent) -> bool:
        previous = self.get(event.segment_id)
        if previous is not None and previous.type == "final":
            return False
        self._latest[event.segment_id] = event
        return True


class TranscriptionSource(Protocol):
    """Stream full segment revisions and support a graceful stop during iteration."""

    def events(self) -> AsyncGenerator[TranscriptionEvent, None]: ...

    def request_stop(self) -> None: ...


class SwiftTranscriptionSource:
    """Owns one Swift process per event stream. Close the iterator if leaving early."""

    def __init__(self, binary: Path, language: str) -> None:
        self.binary = binary.expanduser().absolute()
        self.language = language
        self.segments = TranscriptSegments()
        self._stop_requested = asyncio.Event()
        self._running = False

    def request_stop(self) -> None:
        self._stop_requested.set()

    async def events(self) -> AsyncGenerator[TranscriptionEvent, None]:
        if self._running:
            raise TranscriptionError("This transcription source is already running.")
        self._running = True
        self.segments = TranscriptSegments()
        try:
            async with aclosing(self._stream_events()) as events:
                async for event in events:
                    yield event
        finally:
            self._running = False
            self._stop_requested = asyncio.Event()

    async def _stream_events(self) -> AsyncGenerator[TranscriptionEvent, None]:
        try:
            process = await asyncio.create_subprocess_exec(
                str(self.binary), "transcribe-system", "--language", self.language, "--json",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as error:
            raise TranscriptionError(f"Could not start Swift CLI {self.binary}: {error.strerror or error}") from error

        output = process.stdout
        assert output is not None
        stop_task = asyncio.create_task(self._stop_process(process))
        try:
            while True:
                try:
                    line = await output.readline()
                except ValueError as error:
                    raise TranscriptionError("Transcription event exceeds the subprocess line limit.") from error
                if not line:
                    break
                event = parse_event(line)
                if self.segments.apply(event):
                    yield event

            code = await process.wait()
            interrupted = code == -signal.SIGINT and self._stop_requested.is_set()
            if code != 0 and not interrupted:
                raise TranscriptionError(f"Swift transcription exited with status {code}.")
        finally:
            self.request_stop()
            # Keep draining stdout if the consumer leaves early, so the child can exit.
            try:
                while await output.read(65536):
                    pass
            finally:
                await stop_task

    async def _stop_process(self, process: asyncio.subprocess.Process) -> None:
        await self._stop_requested.wait()
        for signum, timeout in ((signal.SIGINT, 5), (signal.SIGTERM, 2)):
            if process.returncode is not None:
                return
            with suppress(ProcessLookupError):
                process.send_signal(signum)
            try:
                await asyncio.wait_for(process.wait(), timeout)
                return
            except TimeoutError:
                continue
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()
