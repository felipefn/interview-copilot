"""Microphone capture (stage 2 placeholder — not wired up yet)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from . import AudioData


class AudioCaptureUnavailable(RuntimeError):
    """An audio capture implementation was requested but is not available."""


@runtime_checkable
class AudioCapture(Protocol):
    """Records speech from the microphone.

    A stage-2 implementation will use the macOS microphone (e.g. via
    ``sounddevice`` / CoreAudio) with end-of-speech detection. The current
    terminal-only pipeline never calls this.
    """

    def start(self) -> None:
        """Begin listening (allocate the microphone)."""
        ...

    def stop(self) -> None:
        """Release the microphone."""
        ...

    def record_phrase(self) -> AudioData | None:
        """Record until the speaker pauses; ``None`` if nothing was heard."""
        ...


class NullAudioCapture:
    """Stage-1 stand-in satisfying :class:`AudioCapture`.

    Exists only to keep the pipeline's shape complete; it refuses to run so
    an accidental call fails loudly instead of pretending to work.
    """

    def start(self) -> None:
        raise AudioCaptureUnavailable(
            "Microphone capture is not implemented yet (stage 2)."
        )

    def stop(self) -> None:
        raise AudioCaptureUnavailable(
            "Microphone capture is not implemented yet (stage 2)."
        )

    def record_phrase(self) -> AudioData | None:
        raise AudioCaptureUnavailable(
            "Microphone capture is not implemented yet (stage 2)."
        )
