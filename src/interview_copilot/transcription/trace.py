"""Opt-in timing records for the local transcription IPC path."""

import atexit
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
    def __init__(self, file: TextIO, *, minimal: bool = False) -> None:
        self._file = file
        self._minimal = minimal
        self._pending: list[dict[str, int | bool | str]] = []
        self._omitted = 0

    def write(self, kind: str, **fields: int | bool | str) -> None:
        row = {"type": kind, "uptime_ns": uptime_ns(), **fields}
        if not self._minimal:
            self._send(row)
        elif len(self._pending) < 8192:
            self._pending.append(row)
        else:
            self._omitted += 1

    def _send(self, row: dict[str, int | bool | str]) -> None:
        try:
            self._file.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError:
            pass

    def flush(self) -> None:
        for row in self._pending:
            self._send(row)
        self._pending.clear()
        if self._omitted:
            self._send({"type": "trace.omitted", "uptime_ns": uptime_ns(), "count": self._omitted})
            self._omitted = 0
        try:
            self._file.flush()
        except OSError:
            pass

@lru_cache(maxsize=1)
def _open(directory: str, minimal: bool) -> TranscriptionTrace | None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        descriptor = os.open(Path(directory) / f"python-{os.getpid()}.jsonl", flags, 0o600)
        trace = TranscriptionTrace(os.fdopen(descriptor, "w", encoding="utf-8", buffering=-1 if minimal else 1),
                                   minimal=minimal)
        if minimal:
            atexit.register(trace.flush)
        return trace
    except OSError:
        return None


def transcription_trace() -> TranscriptionTrace | None:
    directory = os.environ.get("IC_TRANSCRIPTION_TRACE_DIR")
    return _open(directory, os.environ.get("IC_TRANSCRIPTION_TRACE_MODE") == "minimal") if directory else None
