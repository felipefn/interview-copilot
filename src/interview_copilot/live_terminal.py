"""Presentation of live session events for the interactive terminal."""

from .live_protocol import (
    AnswerCancelled,
    AnswerCompleted,
    AnswerDelta,
    Error,
    Payload,
    QuestionDetected,
    SessionStarted,
    Transcript,
)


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


class TerminalSessionOutput:
    def __init__(self, terminal: LiveTerminal) -> None:
        self._terminal = terminal

    def diagnostic(self, message: str) -> None:
        self._terminal.line(message)

    def emit(
        self, payload: Payload, *, request_id: str | None = None,
        generation_id: str | None = None, segment_id: str | None = None,
    ) -> None:
        match payload:
            case SessionStarted():
                self.diagnostic(
                    f"[live] Profile {payload.profile} | Model {payload.model} | Technical retrieval {payload.strategy}"
                )
            case Transcript(final=True) if payload.text.strip():
                self.diagnostic(f"[final] {payload.text}")
            case QuestionDetected():
                self.diagnostic(
                    f"[question] detected | {payload.kind} | {payload.reason} | {payload.text!r}"
                )
                if payload.deferred:
                    self.diagnostic("[question] Generation active. Latest question is queued.")
                if payload.replaces_segment_ids:
                    self.diagnostic("[question] New question replaced the previous pending question.")
            case AnswerDelta():
                self._terminal.piece(payload.text)
            case AnswerCompleted() | AnswerCancelled() | Error() if generation_id is not None:
                self._terminal.end_suggestion()
