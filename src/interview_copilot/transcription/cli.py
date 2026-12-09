"""Display live transcription events from the Swift CLI."""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from contextlib import aclosing
from pathlib import Path

from .source import SwiftTranscriptionSource, TranscriptionError, TranscriptionSource


async def _show_events(source: TranscriptionSource) -> None:
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGINT, source.request_stop)
    try:
        async with aclosing(source.events()) as events:
            async for event in events:
                print(f"[{event.type}] segment={event.segment_id} {event.timestamp_ms}ms {event.text}", flush=True)
    finally:
        loop.remove_signal_handler(signal.SIGINT)


def run_transcription(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot transcribe-system")
    parser.add_argument("--language", default="en-US", help="speech model locale (default: en-US)")
    parser.add_argument(
        "--swift-binary",
        type=Path,
        default=Path("swift-capture/.build/debug/swift-capture"),
        help="path to the built Swift CLI (default: swift-capture/.build/debug/swift-capture)",
    )
    options = parser.parse_args(args)
    try:
        asyncio.run(_show_events(SwiftTranscriptionSource(options.swift_binary, options.language)))
    except TranscriptionError as error:
        print(f"[error] {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
