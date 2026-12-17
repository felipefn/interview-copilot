"""Streaming transcription events from the Swift system audio CLI."""

from __future__ import annotations

import asyncio
import json
import os
import signal
from collections.abc import AsyncGenerator
from contextlib import aclosing, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from .trace import transcription_trace, uptime_ns


class TranscriptionError(Exception):
    """The transcription process or its event stream failed."""


class AudioCaptureError(TranscriptionError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_CAPTURE_ERRORS = {
    75: ("audio_source_unavailable", "Selected audio source is unavailable. Play audio in the app and refresh the source list."),
    76: ("audio_source_disconnected", "Selected audio source disconnected. Reopen the app or select another source, then restart the session."),
    77: ("audio_permission_denied", "System audio recording permission was denied. Check Screen & System Audio Recording in System Settings."),
    78: ("audio_capture_failed", "Core Audio could not capture the selected source. Check the output device and System Audio Recording access."),
}


@dataclass(frozen=True, slots=True)
class AudioSourceInfo:
    id: str
    name: str
    bundle_id: str | None = None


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

    def __init__(self, binary: Path, language: str, *, audio_source: str = "system") -> None:
        self.binary = binary.expanduser().absolute()
        self.language = language
        self.audio_source = audio_source
        self.segments = TranscriptSegments()
        self._stop_requested = asyncio.Event()
        self._running = False

    async def validate_audio_source(self) -> AudioSourceInfo:
        """Check the selected source before warming the live pipeline."""
        if self.audio_source == "system":
            return AudioSourceInfo("system", "System Audio")
        try:
            process = await asyncio.create_subprocess_exec(
                str(self.binary), "list-audio-sources", "--json",
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                env={key: value for key, value in os.environ.items() if key not in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")},
            )
        except OSError as error:
            raise AudioCaptureError("audio_source_discovery_failed", "Could not start the Swift audio discovery CLI.") from error
        try:
            output, _ = await asyncio.wait_for(process.communicate(), timeout=8)
        except (TimeoutError, asyncio.CancelledError) as error:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
            if isinstance(error, asyncio.CancelledError):
                raise
            raise AudioCaptureError("audio_source_discovery_failed", "Core Audio source discovery timed out.") from error
        if process.returncode in _CAPTURE_ERRORS:
            raise AudioCaptureError(*_CAPTURE_ERRORS[process.returncode])
        try:
            sources = json.loads(output)
            if process.returncode != 0 or not isinstance(sources, list):
                raise ValueError("Invalid source list")
            for item in sources:
                if not isinstance(item, dict):
                    raise ValueError("Invalid source")
                if item.get("id") != self.audio_source:
                    continue
                name, bundle_id = item.get("name"), item.get("bundle_id")
                if not isinstance(name, str) or not name or (bundle_id is not None and not isinstance(bundle_id, str)):
                    raise ValueError("Invalid source metadata")
                if not isinstance(item.get("processes"), list) or not item["processes"]:
                    break
                return AudioSourceInfo(self.audio_source, name, bundle_id)
        except (ValueError, RecursionError) as error:
            raise AudioCaptureError("audio_source_discovery_failed", "The Swift CLI returned an invalid audio source list. Rebuild swift-capture.") from error
        raise AudioCaptureError(*_CAPTURE_ERRORS[75])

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
        args = ["transcribe-system", "--language", self.language, "--json"]
        if self.audio_source != "system":
            args += ["--audio-source", self.audio_source]
        try:
            process = await asyncio.create_subprocess_exec(
                str(self.binary), *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                start_new_session=True,
                env={key: value for key, value in os.environ.items() if key not in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")},
            )
        except OSError as error:
            raise TranscriptionError(f"Could not start Swift CLI {self.binary}: {error.strerror or error}") from error

        output = process.stdout
        assert output is not None
        trace = transcription_trace()
        if trace is not None:
            trace.write("capture.child.started", child_pid=process.pid)
        stop_task = asyncio.create_task(self._stop_process(process))
        try:
            while True:
                try:
                    line = await output.readline()
                except ValueError as error:
                    raise TranscriptionError("Transcription event exceeds the subprocess line limit.") from error
                if not line:
                    break
                received = uptime_ns() if trace is not None else 0
                event = parse_event(line)
                accepted = self.segments.apply(event)
                if trace is not None:
                    trace.write("capture.stdout.received", received_ns=received, segment_id=event.segment_id,
                                final=event.type == "final", audio_ms=event.timestamp_ms, accepted=accepted)
                if accepted:
                    yield event

            code = await process.wait()
            interrupted = code == -signal.SIGINT and self._stop_requested.is_set()
            if code != 0 and not interrupted:
                if code in _CAPTURE_ERRORS:
                    raise AudioCaptureError(*_CAPTURE_ERRORS[code])
                raise TranscriptionError(f"Swift transcription exited with status {code}.")
        finally:
            self.request_stop()
            # Keep draining stdout if the consumer leaves early, so the child can exit.
            try:
                while await output.read(65536):
                    pass
            finally:
                await stop_task
                if trace is not None and process.returncode is not None:
                    trace.write("capture.child.exited", child_pid=process.pid, exit_code=process.returncode)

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
