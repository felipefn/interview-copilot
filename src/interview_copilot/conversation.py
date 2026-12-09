"""Recent, deduplicated transcription context for a live interview."""

from __future__ import annotations

import time
from collections.abc import Callable

from .transcription.source import TranscriptionEvent


class ConversationContextManager:
    WINDOW_SECONDS = 60

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._latest_audio_ms = 0
        self._segments: dict[str, tuple[TranscriptionEvent, float]] = {}
        self._finalized: dict[str, int] = {}

    def apply(self, event: TranscriptionEvent) -> bool:
        """Apply a complete segment revision. Final segments are immutable."""
        if event.segment_id in self._finalized:
            return False
        now = self._clock()
        self._latest_audio_ms = max(self._latest_audio_ms, event.timestamp_ms)
        cutoff_ms = self._prune(now)
        if event.timestamp_ms < cutoff_ms:
            return False
        previous = self._segments.get(event.segment_id)
        if previous is not None and previous[0] == event:
            return False

        self._segments[event.segment_id] = (event, now)
        if event.type == "final":
            self._finalized[event.segment_id] = event.timestamp_ms
        return True

    def snapshot(self) -> tuple[TranscriptionEvent, ...]:
        """Return recent finals and the newest partial if it follows them."""
        self._prune(self._clock())
        finals = []
        latest_partial = None
        for event, received_at in self._segments.values():
            if event.type == "final":
                if event.text.strip():
                    finals.append(event)
            elif latest_partial is None or (event.timestamp_ms, received_at) >= (
                latest_partial[0].timestamp_ms, latest_partial[1],
            ):
                latest_partial = (event, received_at)

        finals.sort(key=lambda event: event.timestamp_ms)
        if latest_partial is not None:
            partial, _ = latest_partial
            if partial.text.strip() and (not finals or partial.timestamp_ms >= finals[-1].timestamp_ms):
                finals.append(partial)
        return tuple(finals)

    def _prune(self, now: float) -> int:
        cutoff_ms = self._latest_audio_ms - self.WINDOW_SECONDS * 1000
        cutoff_time = now - self.WINDOW_SECONDS
        self._segments = {
            segment_id: (event, received_at)
            for segment_id, (event, received_at) in self._segments.items()
            if event.timestamp_ms >= cutoff_ms and received_at >= cutoff_time
        }
        # A replayed final stays deduplicated even if its text expired during a pause.
        self._finalized = {segment_id: stamp for segment_id, stamp in self._finalized.items() if stamp >= cutoff_ms}
        return cutoff_ms
