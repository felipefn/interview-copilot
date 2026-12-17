"""Version 1 of the local live session JSON Lines protocol."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import ClassVar, Literal, TextIO
from uuid import uuid4

from .llm.metrics import CloudMetrics

from .transcription.source import AudioSourceInfo
from .transcription.trace import transcription_trace, uptime_ns

VERSION = 1
MAX_COMMAND_BYTES = 16_384
_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


class CommandType(StrEnum):
    START = "session.start"
    REQUEST = "answer.request"
    REGENERATE = "answer.regenerate"
    CANCEL = "answer.cancel"
    STOP = "session.stop"


type QuestionSource = Literal["original", "interpreted", "corrected"]
MAX_CORRECTION_BYTES = 2048


@dataclass(frozen=True, slots=True)
class Regenerate:
    generation_id: str
    source: QuestionSource
    correction: str | None = None


@dataclass(frozen=True, slots=True)
class Command:
    type: CommandType
    request_id: str
    regeneration: Regenerate | None = None


class CommandError(ValueError):
    def __init__(self, code: str, message: str, request_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.request_id = request_id


def _unique_keys(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate key")
        result[key] = value
    return result


def _reject_constant(_: str) -> object:
    raise ValueError("Non-standard JSON constant")


def parse_command(line: bytes) -> Command:
    if len(line) > MAX_COMMAND_BYTES:
        raise CommandError("line_too_long", "Command exceeds the maximum line size.")
    try:
        value = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_keys, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise CommandError("invalid_json", "Expected one UTF-8 JSON object per line.") from None
    if not isinstance(value, dict):
        raise CommandError("invalid_command", "Expected a command object.")
    request_id = value.get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        raise CommandError("invalid_command", "Expected a valid request_id.")
    fields = {"version", "type", "request_id"}
    if value.get("type") == CommandType.REGENERATE:
        fields.add("regeneration")
    if set(value) != fields:
        raise CommandError("invalid_command", "Unexpected command fields.", request_id)
    if type(value["version"]) is not int or value["version"] != VERSION:
        raise CommandError("unsupported_version", "This backend accepts command version 1.", request_id)
    try:
        kind = CommandType(value["type"])
    except ValueError:
        raise CommandError("unknown_command", "Unknown command type.", request_id) from None
    if kind != CommandType.REGENERATE:
        return Command(kind, request_id)
    data = value["regeneration"]
    if isinstance(data, dict):
        source = data.get("source")
        generation_id = data.get("generation_id")
        correction = data.get("correction")
        expected = {"generation_id", "source", "correction"} if source == "corrected" else {"generation_id", "source"}
        if (set(data) == expected and isinstance(generation_id, str) and _REQUEST_ID.fullmatch(generation_id)
                and source in ("original", "interpreted", "corrected")):
            if source != "corrected" or (
                isinstance(correction, str) and correction.strip() and
                len(correction.encode("utf-8", errors="surrogatepass")) <= MAX_CORRECTION_BYTES and
                not any(0xD800 <= ord(char) <= 0xDFFF or char == "\0" for char in correction)
            ):
                return Command(kind, request_id, Regenerate(generation_id, source, correction))
    raise CommandError("invalid_command", "Invalid regeneration parameters.", request_id)


class CommandLines:
    """Frame a byte stream, discarding oversize lines through the next newline."""

    def __init__(self) -> None:
        self._pending = bytearray()
        self._discarding = False

    def feed(self, chunk: bytes) -> Iterator[Command | CommandError]:
        parts = chunk.split(b"\n")
        for index, part in enumerate(parts):
            ended = index < len(parts) - 1
            if not self._discarding:
                if len(self._pending) + len(part) > MAX_COMMAND_BYTES:
                    self._pending.clear()
                    self._discarding = True
                    yield CommandError("line_too_long", "Command exceeds the maximum line size.")
                else:
                    self._pending.extend(part)
                    if ended:
                        try:
                            yield parse_command(self._pending)
                        except CommandError as error:
                            yield error
                        self._pending.clear()
            if ended:
                self._discarding = False

    def finish(self) -> CommandError | None:
        if self._pending:
            return CommandError("invalid_json", "The last command must end with a newline.")
        return None


@dataclass(frozen=True, slots=True)
class SessionReady:
    type: ClassVar[str] = "session.ready"


@dataclass(frozen=True, slots=True)
class SessionStarting:
    type: ClassVar[str] = "session.starting"


@dataclass(frozen=True, slots=True)
class SessionStarted:
    type: ClassVar[str] = "session.started"
    profile: str
    model: str
    strategy: str
    auto_question: bool
    audio_source: AudioSourceInfo | None = None
    interview_type: str | None = None


@dataclass(frozen=True, slots=True)
class SessionStopped:
    type: ClassVar[str] = "session.stopped"
    reason: Literal["requested", "eof", "interrupted", "source_ended", "error"]


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    timestamp_ms: int
    final: bool

    @property
    def type(self) -> str:
        return "transcription.final" if self.final else "transcription.partial"


@dataclass(frozen=True, slots=True)
class QuestionDetected:
    type: ClassVar[str] = "question.detected"
    text: str
    kind: str
    reason: str
    segment_ids: tuple[str, ...]
    deferred: bool
    replaces_segment_ids: tuple[str, ...] = ()
    question_id: str | None = None
    timestamp_ms: int | None = None


@dataclass(frozen=True, slots=True)
class QuestionNormalized:
    type: ClassVar[str] = "question.normalized"
    text: str
    intents: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TechnicalSource:
    chunk_id: str
    title: str
    section: str
    category: str
    used: bool


@dataclass(frozen=True, slots=True)
class Retrieval:
    type: ClassVar[str] = "retrieval.completed"
    strategy: str
    fallback: bool
    chunks_retrieved: int
    chunks_used: int
    professional_records_retrieved: int
    professional_records_used: int
    sources: tuple[TechnicalSource, ...] = ()


@dataclass(frozen=True, slots=True)
class GenerationConfiguration:
    profile: str
    model: str
    style: str
    english_level: str
    technical_depth: str
    interview_type: str | None = None
    provider: str | None = None


@dataclass(frozen=True, slots=True)
class GenerationProvenance:
    source_generation_id: str
    source: QuestionSource
    input_text: str


@dataclass(frozen=True, slots=True)
class AnswerStarted:
    type: ClassVar[str] = "answer.started"
    origin: Literal["manual", "automatic"]
    segment_ids: tuple[str, ...]
    question_id: str | None = None
    original: str | None = None
    timestamp_ms: int | None = None
    provenance: GenerationProvenance | None = None
    configuration: GenerationConfiguration | None = None


@dataclass(frozen=True, slots=True)
class AnswerDelta:
    type: ClassVar[str] = "answer.delta"
    text: str


@dataclass(frozen=True, slots=True)
class AnswerCompleted:
    type: ClassVar[str] = "answer.completed"


@dataclass(frozen=True, slots=True)
class AnswerCancelled:
    type: ClassVar[str] = "answer.cancelled"
    reason: Literal["requested", "session_stopped"]
    cancel_request_id: str | None = None


@dataclass(frozen=True, slots=True)
class AnswerMetrics:
    type: ClassVar[str] = "answer.metrics"
    technical_retrieval_ms: float | None
    professional_retrieval_ms: float | None
    context_ms: float | None
    first_visible_ms: float | None
    generation_ms: float | None
    end_to_end_ms: float
    question_understanding_ms: float | None
    cited_source_ids: tuple[str, ...] = ()
    cloud: CloudMetrics | None = None


@dataclass(frozen=True, slots=True)
class AnswerInspection:
    type: ClassVar[str] = "answer.inspection"
    index: int
    final: bool
    text: str = ""
    unavailable: bool = False


@dataclass(frozen=True, slots=True)
class Error:
    type: ClassVar[str] = "error"
    code: str
    message: str
    fatal: bool = False


type Payload = (
    SessionReady | SessionStarting | SessionStarted | SessionStopped | Transcript | QuestionDetected
    | QuestionNormalized | Retrieval | AnswerStarted | AnswerDelta | AnswerCompleted | AnswerCancelled
    | AnswerMetrics | AnswerInspection | Error
)


@dataclass(frozen=True, slots=True)
class Event:
    session_id: str
    seq: int
    payload: Payload
    request_id: str | None = None
    generation_id: str | None = None
    segment_id: str | None = None

    def to_json(self) -> str:
        data = {
            "version": VERSION,
            "type": self.payload.type,
            "session_id": self.session_id,
            "seq": self.seq,
            "payload": asdict(self.payload),
        }
        if isinstance(self.payload, SessionStarted) and self.payload.interview_type is None:
            data["payload"].pop("interview_type")
        if isinstance(self.payload, AnswerMetrics) and self.payload.cloud is None:
            data["payload"].pop("cloud")
        if isinstance(self.payload, AnswerStarted) and self.payload.configuration is not None:
            if self.payload.configuration.provider is None:
                data["payload"]["configuration"].pop("provider")
        for field in ("request_id", "generation_id", "segment_id"):
            if (value := getattr(self, field)) is not None:
                data[field] = value
        # ASCII escaping preserves UTF-8 compatibility even under a non-UTF-8 terminal locale.
        return json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


class JsonSessionOutput:
    def __init__(self, stdout: TextIO, stderr: TextIO) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self._session_id = uuid4().hex
        self._seq = 0
        self._disconnected = False
        self._transcription_trace = transcription_trace()
        self.on_disconnect: Callable[[], None] | None = None

    @property
    def session_id(self) -> str:
        return self._session_id

    def emit(
        self, payload: Payload, *, request_id: str | None = None,
        generation_id: str | None = None, segment_id: str | None = None,
    ) -> None:
        if self._disconnected:
            return
        self._seq += 1
        event = Event(self._session_id, self._seq, payload, request_id, generation_id, segment_id)
        try:
            trace = self._transcription_trace if isinstance(payload, Transcript) else None
            write_start = uptime_ns() if trace is not None else 0
            self._stdout.write(event.to_json() + "\n")
            self._stdout.flush()
            if trace is not None:
                trace.write("live.stdout.sent", seq=self._seq, segment_id=segment_id or "",
                            write_start_ns=write_start)
        except BrokenPipeError:
            self._disconnected = True
            if self.on_disconnect is not None:
                self.on_disconnect()

    def diagnostic(self, message: str) -> None:
        with suppress(BrokenPipeError):
            print(message, file=self._stderr, flush=True)
