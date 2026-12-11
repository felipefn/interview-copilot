"""Replay the five fictional questions through the app's Python protocol without recording audio."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = (
    "What is Dart, and why does Flutter use it?",
    "How would you design an idempotent API for retried payment requests?",
    "How would you diagnose intermittent jank caused by work on the Flutter UI isolate?",
    "How do MethodChannel and EventChannel differ?",
    "Describe how you would handle a disagreement on the direction of a migration.",
)


async def generate(source: Path, question: str, rag: bool, inspect: bool) -> tuple[dict, str | None]:
    env = os.environ | {
        "IC_LMSTUDIO_BASE_URL": "http://127.0.0.1:1234/v1",
        "IC_LMSTUDIO_MODEL": "qwen3.5-9b-mlx", "IC_LMSTUDIO_BACKEND": "native",
        "IC_TEMPERATURE": "0", "IC_MAX_TOKENS": "384", "IC_DISABLE_THINKING": "0",
        "IC_INSPECTOR_FIXTURE_PYTHON": sys.executable, "IC_INSPECTOR_FIXTURE_QUESTION": question,
    }
    # Disable optional production transcription tracing for this fictional-only replay.
    for key in ("IC_TRANSCRIPTION_TRACE_DIR", "IC_TRANSCRIPTION_TRACE_MODE"):
        env.pop(key, None)
    args = [
        sys.executable, "-m", "interview_copilot", "live", "--json", "--profile", "mobile",
        "--answer-style", "natural", "--no-auto-question", "--swift-binary", str(source),
        "--candidate", "professional/examples/candidate-fictional.toml",
        "--job-description", "evaluation/stability/job-fictional.md",
    ]
    if not rag:
        args += ["--no-rag"]
    if inspect:
        args += ["--inspect-answers"]
    process = await asyncio.create_subprocess_exec(
        *args, cwd=ROOT, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    assert process.stdin and process.stdout

    async def send(kind: str) -> None:
        process.stdin.write(json.dumps({"version": 1, "type": kind, "request_id": kind}).encode() + b"\n")
        await process.stdin.drain()

    async def next_event(expected: str) -> dict:
        while line := await process.stdout.readline():
            event = json.loads(line)
            if event["type"] == "error":
                raise RuntimeError(f"Backend error {event['payload']['code']}")
            if event["type"] == expected:
                return event
        raise RuntimeError(f"Session exited before {expected}")

    try:
        async with asyncio.timeout(100):
            await next_event("session.ready")
            await send("session.start")
            await next_event("transcription.final")
            started = perf_counter()
            await send("answer.request")
            metrics = await next_event("answer.metrics")
            completed = await next_event("answer.completed")
            received = perf_counter()
            parts = []
            if inspect:
                while True:
                    event = await next_event("answer.inspection")
                    part = event["payload"]
                    assert event["generation_id"] == completed["generation_id"] and part["index"] == len(parts)
                    assert not part["unavailable"]
                    parts.append(part["text"])
                    if part["final"]:
                        break
            diagnostic_received = perf_counter()
            await send("session.stop")
            while line := await process.stdout.readline():
                assert json.loads(line)["type"] != "answer.inspection"
            if await process.wait() != 0:
                raise RuntimeError("Fixture backend reported abnormal shutdown")
            return ({
                **metrics["payload"], "client_request_to_completion_ms": (received - started) * 1000,
                "client_completion_to_diagnostic_ms": (diagnostic_received - received) * 1000 if inspect else None,
            }, "".join(parts) if inspect else None)
    finally:
        if process.returncode is None:
            # Close our command pipe first so production can reap the fictional source.
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 10)
            except TimeoutError:
                process.kill()
                await process.wait()


async def run(output: Path) -> None:
    output.mkdir(mode=0o700, parents=True)
    comparisons = []
    with tempfile.TemporaryDirectory(prefix="ic-inspector-replay-") as temp:
        fixture = Path(temp) / "fixture-capture"
        fixture.write_text("""#!/bin/sh
exec "$IC_INSPECTOR_FIXTURE_PYTHON" -c '
import json, os, signal
print(json.dumps(dict(type="final", segment_id="fixture", text=os.environ["IC_INSPECTOR_FIXTURE_QUESTION"], timestamp_ms=0)), flush=True)
signal.pause()
'
""", encoding="utf-8")
        fixture.chmod(0o700)
        for index, question in enumerate(QUESTIONS, 1):
            for rag in (True, False):
                name = f"q{index:02d}-{'rag' if rag else 'no-rag'}"
                first = (index % 2 == 1) == rag
                pair = {"case": name, "first": "on" if first else "off"}
                for inspect in (first, not first):
                    measured, reported = await generate(fixture, question, rag, inspect)
                    pair["on" if inspect else "off"] = measured
                    if reported is not None:
                        report = json.loads(reported)
                        assert report["status"] == "completed" and report["session_id"]
                        assert report["question"]["original"] == question
                        (output / f"{name}.json").write_text(reported + "\n", encoding="utf-8")
                        (output / f"{name}.json").chmod(0o600)
                comparisons.append(pair)
                print(name, "complete", flush=True)
    (output / "overhead.json").write_text(json.dumps(comparisons, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for fictional evaluation artifacts")
    asyncio.run(run(parser.parse_args().output.resolve()))
