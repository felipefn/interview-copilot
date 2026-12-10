"""Correlate per-clip playback, audio counters, transcriber output, and IPC."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from statistics import median


def rows(file):
    return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


def telemetry(folder, prefix):
    return sorted((entry for file in folder.glob(prefix + "-*.jsonl") for entry in rows(file)),
                  key=lambda entry: entry["uptime_ns"])


def key(row):
    return row["segment_id"], row["audio_ms"], row["final"]


def distribution(values):
    values = [value for value in values if value is not None]
    return {"n": len(values), "min": min(values), "p50": median(values), "max": max(values)} if values else {"n": 0}


def facts(folder):
    run = json.loads((folder / "replay-summary.json").read_text())
    capture = telemetry(folder, "capture")
    python = telemetry(folder, "python")
    driver = rows(folder / "driver.jsonl")
    resources = rows(folder / "resources.jsonl")
    samples = [e for e in capture if e["type"] == "audio.sample"]
    swift_sent = [e for e in capture if e["type"] == "stdout.sent"]
    swift_results = [e for e in capture if e["type"] == "recognizer.result"]
    python_received = [e for e in python if e["type"] == "capture.stdout.received"]
    python_sent = [e for e in python if e["type"] == "live.stdout.sent"]
    live_received = [e for e in driver if e.get("kind") in ("transcription.partial", "transcription.final")]
    swift_keys = Counter(map(key, swift_sent))
    python_keys = Counter(map(key, python_received))
    live_keys = {e["seq"]: e for e in live_received}
    def delta(before, after, stage, field):
        if stage:
            return after[stage][field] - before[stage][field]
        return after[field] - before[field]

    clips = []
    for clip in run["clips"]:
        item = clip.copy()
        start, end = clip["start_ns"], clip["end_ns"]
        previous = [s for s in samples if s["uptime_ns"] <= start]
        subsequent = [s for s in samples if s["uptime_ns"] >= end]
        if previous and subsequent:
            before, after = previous[-1], subsequent[0]
            inside = [s for s in samples if before["uptime_ns"] < s["uptime_ns"] <= after["uptime_ns"]]
            item["audio"] = {
                "sample_window_ms": (after["uptime_ns"] - before["uptime_ns"]) / 1e6,
                **{f"{stage}_{field}": delta(before, after, stage, field)
                   for stage in ("hal", "speech") for field in ("buffers", "frames", "signal_buffers")},
                **{f"{stage}_peak": max(s[stage]["peak"] for s in inside) for stage in ("hal", "speech")},
                **{field: delta(before, after, None, field)
                   for field in ("dropped", "render_errors", "timeline_gap_frames", "timeline_overlap_frames",
                                 "conversions", "conversion_errors", "empty_conversions")},
                "max_render_interval_us": max(s["max_render_interval_us"] for s in inside),
                "queue_high_water_at_end": after["queue_high_water"],
            }
            if "valid_sample_timestamps" in before and "valid_sample_timestamps" in after:
                item["audio"]["valid_sample_timestamps"] = delta(before, after, None, "valid_sample_timestamps")
            final_in_window = [e for e in swift_sent if start <= e["write_start_ns"] <= end + 2_000_000_000 and e["final"]]
            item["recognizer_results_in_window"] = sum(
                start <= e["uptime_ns"] <= end + 2_000_000_000 for e in swift_results)
            item["recognizer_finals_in_window"] = sum(
                start <= e["uptime_ns"] <= end + 2_000_000_000 and e["final"] for e in swift_results)
            item["capture_finals_in_window"] = len(final_in_window)
        observed_source = [e for e in driver if e["type"] == "clip.source" and start <= e["uptime_ns"] <= end]
        if observed_source:
            item["source_client_running"] = observed_source[0].get("running")
        if clip["segment"] is not None:
            item["observation"] = "matched_final_and_detection" if clip["detected_segments"] else "matched_final_without_detection"
        elif "audio" not in item:
            item["observation"] = "unmatched_without_audio_telemetry"
        elif item["audio"]["hal_frames"] == 0:
            item["observation"] = "no_rendered_frames"
        elif item["audio"]["hal_signal_buffers"] == 0:
            item["observation"] = "frames_without_signal_at_hal"
        elif item["audio"]["speech_signal_buffers"] == 0:
            item["observation"] = "signal_at_hal_without_signal_at_analyzer_input"
        elif item["recognizer_results_in_window"] == 0:
            item["observation"] = "signal_forwarded_without_recognizer_result"
        else:
            item["observation"] = "recognizer_events_without_matching_final"
        clips.append(item)

    output = {
        "mode": run["mode"], "trace": run["trace"], "player": run.get("player", "say"),
        "gap_s": run["gap_s"], "capture_window_s": run["capture_window_s"],
        "clips": clips, "event_counts": run["event_counts"], "duplicate_final_ids": run["duplicated_final_ids"],
        "duplicate_generation_outcomes": run["duplicate_generation_outcomes"], "return_code": run["return_code"],
        "audio_sample_rows": len(samples),
        "first_partial_ms": distribution([c["first_partial_ms"] for c in clips]),
        "final_after_end_ms": distribution([c["final_after_end_ms"] for c in clips]),
        **{f"capture_{field}": distribution([e.get("capture", {}).get(field) for e in resources])
           for field in ("rss_kib", "cpu_pct")},
    }
    if samples:
        first_by_key = {}
        for record in swift_sent:
            first_by_key.setdefault(key(record), []).append(record["write_start_ns"])
        upstream_latencies = []
        for record in python_received:
            values = first_by_key.get(key(record))
            if values:
                upstream_latencies.append((record["received_ns"] - values.pop(0)) / 1e6)
        output["ipc"] = {
            "recognizer_results": len(swift_results), "swift_stdout": len(swift_sent),
            "python_received": len(python_received), "python_accepted": sum(e["accepted"] for e in python_received),
            "live_sent": len(python_sent), "driver_received": len(live_received),
            "swift_without_python": sum((swift_keys - python_keys).values()),
            "python_without_swift": sum((python_keys - swift_keys).values()),
            "live_without_driver": len({e["seq"] for e in python_sent} - live_keys.keys()),
            "capture_to_python_ms": distribution(upstream_latencies),
            "python_to_driver_ms": distribution([(live_keys[e["seq"]]["received_ns"] - e["write_start_ns"]) / 1e6
                                                  for e in python_sent if e["seq"] in live_keys]),
        }
        output["final_counters"] = samples[-1]
        output["capture_tasks"] = [e["type"] for e in capture if e["type"].endswith((".started", ".exited", ".stopped"))]
        output["child_exit"] = next((e["exit_code"] for e in python if e["type"] == "capture.child.exited"), None)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("matrix", type=Path)
    folder = parser.parse_args().matrix
    runs = {path.name: facts(path) for path in sorted(folder.iterdir()) if (path / "replay-summary.json").exists()}
    (folder / "analysis.json").write_text(json.dumps(runs, indent=2) + "\n")
    all_clips = [{"run": name, **{k: v for k, v in clip.items() if k != "audio"}, **clip.get("audio", {})}
                 for name, run in runs.items() for clip in run["clips"]]
    if all_clips:
        with (folder / "per-clip.csv").open("w", newline="") as file:
            writer = csv.DictWriter(file, sorted({key for row in all_clips for key in row}))
            writer.writeheader()
            writer.writerows(all_clips)
