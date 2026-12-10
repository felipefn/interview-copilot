"""Opt-in timing records for the local transcription IPC path."""

from functools import lru_cache
import json
import os
from pathlib import Path
import time
from typing import TextIO


def uptime_ns() -> int:
    if hasattr(time, "CLOCK_UPTIME_RAW"):
        return time.clock_gettime_ns(time.CLOCK_UPTIME_RAW)
    return time.monotonic_ns()


class TranscriptionTrace:
    def __init__(self, file: TextIO) -> None:
        self._file = file

    def write(self, kind: str, **fields: int | bool | str) -> None:
        try:
            row = {"type": kind, "uptime_ns": uptime_ns(), **fields}
            self._file.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError:
            pass


@lru_cache(maxsize=1)
def _open(directory: str) -> TranscriptionTrace | None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        descriptor = os.open(Path(directory) / f"python-{os.getpid()}.jsonl", flags, 0o600)
        return TranscriptionTrace(os.fdopen(descriptor, "w", encoding="utf-8", buffering=1))
    except OSError:
        return None


def transcription_trace() -> TranscriptionTrace | None:
    directory = os.environ.get("IC_TRANSCRIPTION_TRACE_DIR")
    return _open(directory) if directory else None
