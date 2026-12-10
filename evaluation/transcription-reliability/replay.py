"""Play individual fixture questions through macOS and correlate their real live events."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import asynccontextmanager, suppress
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from interview_copilot.transcription.trace import uptime_ns

ROOT = Path(__file__).resolve().parents[2]
AFFECTED = (49, 56, 60)
SEED = "How would you design a mobile synchronization service, including conflict resolution, offline retries, fault isolation, and monitoring?"
CAPTURE = ROOT / "swift-capture/.build/debug/swift-capture"


async def run_without_llm(binary):
    # The normal live state machine and detector run; the stream yields no model output.
    from interview_copilot.live import SessionPipeline, run_live_session
    from interview_copilot.live_protocol import JsonSessionOutput
    from interview_copilot.question_detection import QuestionDetector
    from interview_copilot.transcription.source import SwiftTranscriptionSource

    async def stream(snapshot, metrics, emit):
        for piece in ():
            yield piece

    @asynccontextmanager
    async def pipeline(report):
        yield SessionPipeline("mobile", "fixture-no-inference", "disabled", stream)

    source = SwiftTranscriptionSource(binary, "en-US")
    code = await run_live_session(source, None, sys.stdin.fileno(), detector=QuestionDetector(),
                                  protocol=JsonSessionOutput(sys.stdout, sys.stderr),
                                  open_pipeline=pipeline, validate_audio=source.validate_audio_source)
    raise SystemExit(code)


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", ""))


def similarity(expected, actual):
    return SequenceMatcher(a=words(expected), b=words(actual), autojunk=False).ratio()


class Replay:
    def __init__(self, path, process, playback_files):
        self.path = path
        self.process = process
        self.events = []
        self.ready = asyncio.Event()
        self.pending = set()
        self.terminal = Counter()
        self.counter = 0
        self.playback_files = playback_files
        self.trace = (path / "driver.jsonl").open("w", buffering=1)

    def write(self, event_type, **metadata):
        now = uptime_ns()
        self.trace.write(json.dumps({"type": event_type, "uptime_ns": now, **metadata}) + "\n")
        return now

    async def output(self):
        async for line in self.process.stdout:
            received = uptime_ns()
            event = json.loads(line)
            self.events.append((received, event))
            kind = event["type"]
            generation = event.get("generation_id")
            if kind == "answer.started":
                self.pending.add(generation)
            elif kind in ("answer.completed", "answer.cancelled", "error") and generation:
                self.pending.discard(generation)
                self.terminal[generation] += 1
            if kind != "answer.delta":
                payload = event["payload"]
                safe = {key: payload[key] for key in ("deferred", "segment_ids", "timestamp_ms", "final", "fatal", "code", "reason",
                                                        "first_visible_ms", "generation_ms", "end_to_end_ms")
                        if key in payload}
                self.write("live.received", received_ns=received, kind=kind, seq=event["seq"],
                           segment=event.get("segment_id"), generation=generation, **safe)

    async def stderr(self):
        # Only readiness is retained. stderr can contain ordinary diagnostics.
        async for line in self.process.stderr:
            if b"Transcribing " in line:
                self.ready.set()

    async def resources(self):
        with (self.path / "resources.jsonl").open("w", buffering=1) as file:
            while self.process.returncode is None:
                ps = await asyncio.create_subprocess_exec("/bin/ps", "-axo", "pid=,ppid=,rss=,%cpu=,comm=",
                                                           stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                data, _ = await ps.communicate()
                groups = {}
                for line in data.decode().splitlines():
                    pid, parent, rss, cpu, name = line.split(maxsplit=4)
                    if int(pid) == self.process.pid:
                        label = "python"
                    elif int(parent) == self.process.pid and "swift-capture" in name:
                        label = "capture"
                    else:
                        continue
                    groups[label] = {"pid": int(pid), "rss_kib": int(rss), "cpu_pct": float(cpu)}
                file.write(json.dumps({"uptime_ns": uptime_ns(), **groups}) + "\n")
                await asyncio.sleep(.8)

    async def command(self, kind):
        self.counter += 1
        self.write("command", kind=kind)
        command = {"version": 1, "type": kind, "request_id": str(self.counter)}
        self.process.stdin.write((json.dumps(command) + "\n").encode())
        await self.process.stdin.drain()

    async def until(self, condition, timeout):
        async with asyncio.timeout(timeout):
            while not condition():
                if self.process.returncode is not None:
                    raise RuntimeError(f"Backend exited: {self.process.returncode}")
                await asyncio.sleep(.02)

    async def speak(self, marker, text, *, cancel=False, settle=2.0):
        begin = self.write("clip.start", clip=marker, active=sorted(self.pending))
        command = ("/usr/bin/afplay", str(self.playback_files[text])) if self.playback_files else (
            "/usr/bin/say", "-v", "Samantha", "-r", "195", text)
        audio = await asyncio.create_subprocess_exec(*command,
                                                      stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        self.write("clip.spawned", clip=marker, pid=audio.pid)
        check = asyncio.create_task(self.observe_source(marker, audio.pid)) if self.playback_files else None
        try:
            if cancel:
                await asyncio.sleep(.6)
                if self.pending and audio.returncode is None:
                    await self.command("answer.cancel")
            code = await asyncio.wait_for(audio.wait(), 25)
        finally:
            if check is not None:
                await check
            if audio.returncode is None:
                audio.kill()
                await audio.wait()
        end = self.write("clip.end", clip=marker, exit_code=code, active=sorted(self.pending))
        if code:
            raise RuntimeError(f"Playback exited with status {code}")
        await asyncio.sleep(settle)
        return begin, end

    async def observe_source(self, marker, pid):
        await asyncio.sleep(.8)
        lookup = await asyncio.create_subprocess_exec(str(CAPTURE), "list-audio-sources", "--json",
                                                      stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            output, _ = await asyncio.wait_for(lookup.communicate(), 3)
            matches = [p for src in json.loads(output) for p in src["processes"] if p["pid"] == pid]
            self.write("clip.source", clip=marker, present=bool(matches),
                       running=any(p["is_running_output"] for p in matches))
        except (ValueError, KeyError, TimeoutError):
            self.write("clip.source", clip=marker, available=False)
        finally:
            if lookup.returncode is None:
                lookup.kill()
                await lookup.wait()

    def match(self, marker, expected, begin, end):
        events = [(ts, event) for ts, event in self.events if begin <= ts <= end + 2_000_000_000]
        finals = [(similarity(expected, e["payload"]["text"]), ts, e) for ts, e in events if e["type"] == "transcription.final"]
        score, ts, matched = max(finals, key=lambda row: row[0], default=(0.0, None, None))
        segment = matched.get("segment_id") if matched and score >= .66 else None
        partials = [at for at, e in events if segment is not None and e["type"] == "transcription.partial" and e.get("segment_id") == segment]
        detections = [(at, e["payload"]["segment_ids"]) for at, e in events if e["type"] == "question.detected"
                      and segment is not None and segment in e["payload"]["segment_ids"]]
        active = {}
        for at, e in self.events:
            if e["type"] == "answer.started":
                active[e["generation_id"]] = [at, None]
            elif e["type"] in ("answer.completed", "answer.cancelled", "error") and e.get("generation_id") in active:
                active[e["generation_id"]][1] = at
        return {"clip": marker, "start_ns": begin, "end_ns": end, "segment": segment, "score": round(score, 4),
                "partials": len(partials), "first_partial_ms": (partials[0] - begin) / 1e6 if partials else None,
                "final_after_end_ms": (ts - end) / 1e6 if segment is not None else None,
                "detection_after_end_ms": (detections[0][0] - end) / 1e6 if detections else None,
                "detected_segments": detections[0][1] if detections else [],
                "ambient_or_matched_finals": len(finals),
                "active_at_start": [g for g, (start, stop) in active.items() if start < begin and (stop is None or stop >= begin)],
                "ended_during_playback": [g for g, (start, stop) in active.items() if start < begin and stop is not None and begin <= stop <= end]}


async def prepare_playback(fixture, directory):
    files = {}
    for index, text in enumerate(fixture):
        destination = Path(directory) / f"synthetic-{index}.aiff"
        speech = await asyncio.create_subprocess_exec("/usr/bin/say", "-v", "Samantha", "-r", "195",
                                                      "-o", str(destination), text)
        if await speech.wait() != 0:
            raise RuntimeError("Could not synthesize the fixture")
        files[text] = destination
    return files


async def run(args, temporary):
    os.umask(0o077)
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    binary = CAPTURE
    fixture = (ROOT / "evaluation/stability/questions.tsv").read_text().splitlines()
    playback_files = {}
    if args.player == "afplay":
        playback_files = await prepare_playback([fixture[n - 1].split("\t", 1)[1] for n in AFFECTED] + [SEED], temporary)
    env = os.environ | {"IC_LMSTUDIO_MODEL": "qwen3.5-9b-mlx", "IC_DISABLE_THINKING": "0",
                        "IC_TEMPERATURE": "0", "IC_MAX_TOKENS": "384", "IC_LMSTUDIO_BACKEND": "native",
                        "IC_LMSTUDIO_BASE_URL": "http://127.0.0.1:1234/v1"}
    env.pop("IC_TRANSCRIPTION_TRACE_DIR", None)
    if args.trace:
        env["IC_TRANSCRIPTION_TRACE_DIR"] = str(directory)
    command = [sys.executable, __file__, "--without-llm", str(binary)] if args.mode == "none" else [
        str(ROOT / ".venv/bin/interview-copilot"), "live", "--json", "--profile", "mobile", "--language", "en-US",
        "--auto-question", "--swift-binary", str(binary),
    ]
    process = await asyncio.create_subprocess_exec(*command, cwd=ROOT, env=env, stdin=asyncio.subprocess.PIPE,
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    replay = Replay(directory, process, playback_files)
    read = asyncio.create_task(replay.output())
    errors = asyncio.create_task(replay.stderr())
    resources = asyncio.create_task(replay.resources())
    summary = {"mode": args.mode, "trace": args.trace, "player": args.player, "gap_s": args.gap, "clips": []}
    try:
        await replay.until(lambda: bool(replay.events), 8)
        await replay.command("session.start")
        await asyncio.wait_for(replay.ready.wait(), 35)
        started = uptime_ns()
        for index, marker in enumerate(AFFECTED * args.repeats):
            await replay.until(lambda: not replay.pending, 30)
            if args.mode in ("busy", "cancel"):
                prior = len(replay.events)
                await replay.speak(f"seed-{index}", SEED, settle=0)
                await replay.until(lambda: any(e["type"] == "answer.delta" for _, e in replay.events[prior:]), 25)
            text = fixture[marker - 1].split("\t", 1)[1]
            begin, end = await replay.speak(marker, text, cancel=args.mode == "cancel")
            summary["clips"].append(replay.match(marker, text, begin, end))
            if index < len(AFFECTED) * args.repeats - 1:
                await asyncio.sleep(args.gap)
        summary["capture_window_s"] = (uptime_ns() - started) / 1e9
    finally:
        if process.returncode is None:
            with suppress(BrokenPipeError, ConnectionResetError):
                await replay.command("session.stop")
            try:
                await asyncio.wait_for(process.wait(), 20)
            except TimeoutError:
                process.terminate()
                await asyncio.wait_for(process.wait(), 5)
        await asyncio.gather(read, errors, resources)
        replay.trace.close()
    finals = [e["segment_id"] for _, e in replay.events if e["type"] == "transcription.final"]
    summary.update(return_code=process.returncode, final_segments=len(finals),
                   duplicated_final_ids=sorted(segment for segment, count in Counter(finals).items() if count > 1),
                   event_counts=dict(Counter(e["type"] for _, e in replay.events)),
                   duplicate_generation_outcomes={g: count for g, count in replay.terminal.items() if count > 1})
    (directory / "replay-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return process.returncode


if __name__ == "__main__":
    if sys.argv[1:2] == ["--without-llm"]:
        asyncio.run(run_without_llm(Path(sys.argv[2])))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("output", type=Path)
        parser.add_argument("--mode", choices=("none", "sequential", "busy", "cancel"), default="none")
        parser.add_argument("--trace", action="store_true")
        parser.add_argument("--gap", type=float, default=3)
        parser.add_argument("--repeats", type=int, default=1)
        parser.add_argument("--player", choices=("say", "afplay"), default="say")
        options = parser.parse_args()
        with TemporaryDirectory(prefix="ic-transcription-fixture-") as temporary:
            raise SystemExit(asyncio.run(run(options, temporary)))
