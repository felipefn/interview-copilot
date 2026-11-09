"""Speech-to-text (stage 2 placeholder: local Whisper)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..audio import AudioData


@runtime_checkable
class Transcriber(Protocol):
    """Turns recorded audio into the English question it contains."""

    def transcribe(self, audio: AudioData) -> str:
        """Return the transcript (the interviewer's question) as text."""
        ...


class WhisperTranscriber:
    """Placeholder for the Whisper integration (stage 2).

    Will run a *local* Whisper model (e.g. ``faster-whisper``) on
    ``audio`` and return the transcribed English question. Nothing is
    downloaded or implemented in stage 1 — the class exists so the rest of
    the pipeline can already be written against the :class:`Transcriber`
    protocol.
    """

    def __init__(self, model_name: str = "small") -> None:
        self.model_name = model_name

    def transcribe(self, audio: AudioData) -> str:
        raise NotImplementedError(
            "Whisper transcription is planned for stage 2; "
            "type your question in the terminal for now."
        )
