"""Audio primitives for the future microphone pipeline (stage 2).

Nothing in stage 1 records audio; these types exist so that the capture and
transcription seams have a stable shape to build on.
"""

from dataclasses import dataclass

__all__ = ["AudioData"]


@dataclass(frozen=True)
class AudioData:
    """A recorded phrase, ready to hand to a transcriber (e.g. Whisper)."""

    pcm: bytes  # little-endian, signed 16-bit samples
    sample_rate: int = 16_000
    channels: int = 1

    @property
    def duration_seconds(self) -> float:
        bytes_per_second = self.sample_rate * self.channels * 2
        return len(self.pcm) / bytes_per_second if bytes_per_second else 0.0
