"""Run a balanced, bounded, real-audio crossover without LLM inference."""
import argparse
import asyncio
from collections import Counter
from contextlib import suppress
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "evaluation/transcription-reliability"))

from replay import CAPTURE, Replay, prepare_playback
from interview_copilot.transcription.trace import uptime_ns

ORDER = "ABCCBA"
CLIPS = (49, 56, 60, 56, 60) * 2
GAPS = (5, 5, 30, 5, 5, 5, 30, 5, 5)
WAKE_OBSERVATION = 2.2


def records(paths):
    return [json.loads(line) for path in paths for line in path.read_text().splitlines()]


def evidence(folder, clip):
    swift = records(folder.glob("capture-*.jsonl"))
    python = records(folder.glob("python-*.jsonl"))
    samples = sorted((r for r in swift if r["type"] == "audio.sample"), key=lambda r: r["uptime_ns"])
    start = clip["playback"]["signal_start_ns"] or clip["start_ns"]
    end = clip["playback"]["played_back_ns"]
    before = next((r for r in reversed(samples) if r["uptime_ns"] <= start), None)
    after = next((r for r in samples if r["uptime_ns"] >= end), None)
    stages = {"source_rms": clip["playback"]["rms"], "source_frames": clip["playback"]["rendered_frames"]}
    if before and after:
        stages["sample_window_s"] = (after["uptime_ns"] - before["uptime_ns"]) / 1e9
        for stage in ("hal", "speech"):
            for key in ("frames", "buffers", "samples_measured"):
                stages[f"{stage}_{key}"] = after[stage][key] - before[stage][key]
            count = stages[f"{stage}_samples_measured"]
            stages[f"{stage}_rms"] = math.sqrt(max(0, after[stage]["energy_q24"] - before[stage]["energy_q24"])
                                                / (16_777_216 * count)) if count > 0 else None
        for key in ("dropped", "render_errors", "valid_sample_timestamps", "timeline_gap_frames",
                    "timeline_overlap_frames", "conversions", "conversion_errors", "empty_conversions"):
            stages[key] = after[key] - before[key]
        stages["queue_high_water"] = after["queue_high_water"]
    boundary = clip["decision_ns"]
    for name, stream, event_type, ts_key in (
        ("recognized", swift, "recognizer.result", "uptime_ns"),
        ("swift_sent", swift, "stdout.sent", "write_start_ns"),
        ("python_received", python, "capture.stdout.received", "received_ns"),
        ("live_sent", python, "live.stdout.sent", "write_start_ns"),
    ):
        stages[name] = sum(e["type"] == event_type and start <= e[ts_key] <= boundary for e in stream)
    stages["trace_omitted"] = sum(e["count"] for e in swift + python if e["type"] == "trace.omitted")
    first = start
    for event_type in ("capture.started", "analyzer.started", "results.started"):
        stamp = next((e["uptime_ns"] for e in swift if e["type"] == event_type), None)
        stages[f"{event_type}_lead_ms"] = (first - stamp) / 1e6 if stamp is not None else None
    if clip["segment"] is not None:
        stages["location"] = "matched_final"
    elif stages["trace_omitted"] or before is None or after is None:
        stages["location"] = "insufficient_trace"
    elif stages["source_rms"] < .001 or stages["source_frames"] == 0:
        stages["location"] = "no_player_mixer_signal"
    elif stages["hal_frames"] == 0:
        stages["location"] = "no_hal_frames"
    elif stages["hal_rms"] is not None and stages["hal_rms"] < .0001:
        stages["location"] = "no_hal_signal_despite_player_signal"
    elif stages["speech_frames"] == 0 or (stages["speech_rms"] is not None and stages["speech_rms"] < .0001):
        stages["location"] = "signal_not_forwarded_to_analyzer_sequence"
    elif not stages["recognized"]:
        stages["location"] = "no_recognizer_result_despite_signal_forwarded"
    elif stages["recognized"] > stages["swift_sent"]:
        stages["location"] = "recognizer_to_swift_stdout"
    elif stages["swift_sent"] > stages["python_received"]:
        stages["location"] = "swift_to_python_pipe"
    elif stages["python_received"] > stages["live_sent"]:
        stages["location"] = "python_filter_or_emission"
    else:
        stages["location"] = "events_present_without_matching_final"
    return stages


async def playback(path):
    process = await asyncio.create_subprocess_exec(str(ROOT / "swift-capture/.build/playback-witness"), str(path),
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(process.communicate(), 14)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return json.loads(out) | {"exit_code": process.returncode, "pid": process.pid}


async def arm(folder, mode, configurations, assets, deadline, expected_device):
    folder.mkdir(mode=0o700)
    env = os.environ.copy()
    for key in ("IC_TRANSCRIPTION_TRACE_DIR", "IC_TRANSCRIPTION_TRACE_MODE"):
        env.pop(key, None)
    if mode != "A":
        env["IC_TRANSCRIPTION_TRACE_DIR"] = str(folder)
        env["IC_TRANSCRIPTION_TRACE_MODE"] = "minimal" if mode == "B" else "full"
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(ROOT / "evaluation/transcription-reliability/replay.py"), "--without-llm", str(CAPTURE),
        cwd=ROOT, env=env, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    replay = Replay(folder, process, {})
    tasks = (asyncio.create_task(replay.output()), asyncio.create_task(replay.stderr()))
    clips = []
    stopped_for = None
    try:
        await replay.until(lambda: bool(replay.events), 8)
        await replay.command("session.start")
        await asyncio.wait_for(replay.ready.wait(), 25)
        ready = replay.write("backend.capture_message")
        await asyncio.sleep(.5)
        for index, marker in enumerate(CLIPS):
            if uptime_ns() + 20_000_000_000 >= deadline:
                stopped_for = "time_limit"
                break
            begin = replay.write("clip.start", clip=marker, ordinal=index + 1)
            text = configurations[marker]
            witness = await playback(assets[text])
            end = replay.write("clip.end", clip=marker, ordinal=index + 1, **witness)
            await asyncio.sleep(WAKE_OBSERVATION)
            clip = replay.match(marker, text, begin, end)
            observed = [e for ts, e in replay.events if begin <= ts <= end + 2_000_000_000
                        and e["type"].startswith("transcription.")]
            clip.update(ordinal=index + 1, playback=witness, decision_ns=uptime_ns(),
                        ready_lead_ms=(begin - ready) / 1e6,
                        observed_partials=sum(e["type"] == "transcription.partial" for e in observed),
                        observed_finals=sum(e["type"] == "transcription.final" for e in observed))
            clips.append(clip)
            if expected_device is None:
                expected_device = witness["output_device"]
            if witness["exit_code"] or witness["output_device"] != expected_device or witness["output_device_after"] != expected_device:
                stopped_for = "playback_error_or_route_changed"
                break
            if mode != "A" and clip["segment"] is None:
                stopped_for = "instrumented_miss"
                break
            if index < len(GAPS):
                gap_deadline = end + GAPS[index] * 1_000_000_000
                await asyncio.sleep(max(0, (gap_deadline - uptime_ns()) / 1e9))
    finally:
        if process.returncode is None:
            with suppress(BrokenPipeError, ConnectionResetError):
                await replay.command("session.stop")
            try:
                await asyncio.wait_for(process.wait(), 15)
            except TimeoutError:
                process.terminate()
                await asyncio.wait_for(process.wait(), 5)
        await asyncio.gather(*tasks)
        replay.trace.close()
    finals = [e["segment_id"] for _, e in replay.events if e["type"] == "transcription.final"]
    for clip in clips:
        if mode != "A":
            clip["stages"] = evidence(folder, clip)
        clip["outcome"] = "match" if clip["segment"] is not None else (
            "no_events" if not (clip["observed_partials"] or clip["observed_finals"]) else "unmatched_events")
    result = {"mode": mode, "clips": clips, "stopped_for": stopped_for, "exit_code": process.returncode,
              "finals": len(finals), "duplicate_finals": len(finals) - len(set(finals))}
    (folder / "arm.json").write_text(json.dumps(result, indent=2) + "\n")
    return result, expected_device


async def run(output, temporary):
    os.umask(0o077)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    started = uptime_ns()
    lines = (ROOT / "evaluation/stability/questions.tsv").read_text().splitlines()
    fixture = {number: lines[number-1].split("\t", 1)[1] for number in set(CLIPS)}
    asset_files = await prepare_playback(fixture.values(), temporary)
    config = {"order": ORDER, "clips_per_arm": CLIPS, "gap_s": GAPS, "playback_volume": 1.0, "source": "system",
              "mode": "no LLM", "clip_limit": 60, "time_limit_s": 1800,
              "fixture_sha256": {clip: hashlib.sha256(asset_files[text].read_bytes()).hexdigest() for clip, text in fixture.items()}}
    (output / "protocol.json").write_text(json.dumps(config, indent=2) + "\n")
    results = []
    device = None
    for index, mode in enumerate(ORDER, 1):
        if uptime_ns() + 40_000_000_000 >= started + 1800_000_000_000:
            break
        result, device = await arm(output / f"{index:02d}-{mode}", mode, fixture, asset_files,
                                   started + 1800_000_000_000, device)
        results.append(result)
        print(f"arm {index} {mode}: {dict(Counter(clip['outcome'] for clip in result['clips']))}", flush=True)
        if result["stopped_for"] or result["exit_code"] != 0:
            break
    total = sum(len(a["clips"]) for a in results)
    aggregate = {mode: dict(Counter(c["outcome"] for a in results if a["mode"] == mode for c in a["clips"])) for mode in "ABC"}
    summary = {"configuration": config, "played": total, "elapsed_s": (uptime_ns()-started)/1e9, "device": device,
               "by_mode": aggregate, "arms": results}
    (output / "results.json").write_text(json.dumps(summary, indent=2) + "\n")
    flat = [{"arm": index, "mode": arm["mode"], **{k: v for k, v in clip.items() if k not in ("stages", "playback")},
             **{f"player_{k}": v for k, v in clip["playback"].items()}, **clip.get("stages", {})}
            for index, arm in enumerate(results, 1) for clip in arm["clips"]]
    if flat:
        with (output / "clips.csv").open("w", newline="") as file:
            csv_output = csv.DictWriter(file, sorted({key for row in flat for key in row}))
            csv_output.writeheader()
            csv_output.writerows(flat)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="ic-controlled-voice-") as directory:
        asyncio.run(run(args.output, directory))
