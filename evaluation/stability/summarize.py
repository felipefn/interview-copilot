"""Summarize measured real-audio runs without retaining transcript text."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import math
import statistics


def jsonl(path):
    if not path.exists():
        return []
    return [json.loads(row) for row in path.read_text().splitlines() if row]


def stats(values):
    samples = sorted(value for value in values if isinstance(value, (int, float)) and math.isfinite(value))
    if not samples:
        return {"n": 0}
    rank = lambda p: samples[math.ceil(p * len(samples)) - 1]
    return {"n": len(samples), "min": samples[0], "p50": rank(.50), "p95": rank(.95), "p99": rank(.99), "max": samples[-1]}


def save_csv(path, rows):
    fields = sorted(set().union(*(row.keys() for row in rows)))
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def summarize(directory):
    events = jsonl(directory / "events.jsonl")
    resources = jsonl(directory / "resources.jsonl")
    probes = jsonl(directory / "prompt-context.jsonl")
    by_type = {}
    for event in events:
        by_type.setdefault(event["type"], []).append(event)
    start = by_type["windows.begin"][0]["unix_s"]
    end = by_type.get("windows.end", []) or events[-1:]
    duration = end[0]["unix_s"] - start
    settings = json.loads((directory / "environment.json").read_text())

    def period(stamp):
        if stamp < start:
            return "preparation"
        if stamp >= start + duration:
            return "shutdown"
        return ("early", "middle", "late")[min(2, int((stamp - start) / max(duration, .001) * 3))]

    fields = ("technicalRetrievalMs", "professionalRetrievalMs", "contextMs", "firstVisibleMs",
              "generationMs", "endToEndMs", "questionUnderstandingMs")
    latency = []
    for event in by_type.get("answer.metrics", []):
        latency.append({key: event[key] for key in ("unix_s", "slot", "generation", *fields) if key in event})

    # Clip assignment uses event arrival order, not a transcript string or word alignment.
    # Limit clip measures to primary clips without a second prompt in the same slot.
    clips = []
    finalized = by_type.get("transcription.final", [])
    partials = by_type.get("transcription.partial", [])
    detects = by_type.get("question.detected", [])
    begins = [e for e in by_type.get("clip.begin", []) if e["clip"] == "primary"]
    ended = {e["slot"]: e for e in by_type.get("clip.end", []) if e["clip"] == "primary"}
    for i, clip in enumerate(begins):
        slot = clip["slot"]
        begun = clip["unix_s"]
        until = begins[i + 1]["unix_s"] if i + 1 < len(begins) else start + duration
        offset = ended.get(slot, {}).get("unix_s")
        extra = [e for e in by_type.get("clip.begin", []) if e["slot"] == slot and e["clip"] == "extra"]
        extra_ends = [e["unix_s"] for e in by_type.get("clip.end", []) if e["slot"] == slot and e["clip"] == "extra"]
        # A long idle slot can contain ambient system audio. Keep its events in the
        # raw trace, but do not attribute them to the TTS clip.
        close = min(until, (max(extra_ends) if extra_ends else offset) + 5.0) if offset else until
        first = [e for e in partials if begun <= e["unix_s"] < close]
        finals = [e for e in finalized if begun <= e["unix_s"] < close]
        questions = [e for e in detects if begun <= e["unix_s"] < close]
        row = {"slot": slot, "unix_s": begun, "kind": clip["kind"], "partials": len(first),
               "finals": len(finals), "detections": len(questions), "extra": len(extra),
               "extra_started_active": bool(extra and extra[0]["active"])}
        if not extra:
            if first:
                row["firstPartialFromPlaybackStartMs"] = (first[0]["unix_s"] - begun) * 1000
            if finals and offset:
                row["firstFinalFromPlaybackEndMs"] = (finals[0]["unix_s"] - offset) * 1000
            if questions and offset:
                row["firstDetectionFromPlaybackEndMs"] = (questions[0]["unix_s"] - offset) * 1000
                candidate = {e["segment"]: e for e in finals}.get(questions[0].get("segment"))
                if candidate:
                    row["firstDetectionFromMatchingFinalMs"] = (questions[0]["unix_s"] - candidate["unix_s"]) * 1000
        clips.append(row)

    flat_resources = []
    for row in resources:
        flat = {key: value for key, value in row.items() if not isinstance(value, dict)}
        flat["period"] = period(row["unix_s"])
        flat.update({"vm_" + key: value for key, value in row["vm_stat_pages"].items()})
        for group, values in row["groups"].items():
            for metric, value in values.items():
                flat[group + "_" + metric] = ",".join(map(str, value)) if isinstance(value, list) else value
        flat_resources.append(flat)
    merged_fields = {key for row in latency + clips for key in row if key.endswith("Ms")}
    groups = ("early", "middle", "late")
    quantiles = {}
    for metric in sorted(merged_fields):
        rows = [r for r in latency + clips if metric in r]
        quantiles[metric] = {"all": stats([r[metric] for r in rows])}
        quantiles[metric].update({group: stats([r[metric] for r in rows if period(r["unix_s"]) == group]) for group in groups})

    numeric = sorted({key for row in flat_resources for key, value in row.items()
                      if key != "unix_s" and isinstance(value, (int, float))})
    resource_summary = {}
    active_rows = [r for r in flat_resources if r["period"] in groups]
    for metric in numeric:
        resource_summary[metric] = {
            "all": stats([r.get(metric) for r in active_rows]),
            **{group: stats([r.get(metric) for r in active_rows if r["period"] == group]) for group in groups},
        }

    def probe_stats(kind, key):
        selected = [r for r in probes if r["type"] == kind]
        return {"all": stats([r.get(key) for r in selected]),
                **{group: stats([r.get(key) for r in selected if period(r["unix_s"]) == group]) for group in groups}}

    starts = {e["generation"] for e in by_type.get("answer.started", [])}
    errors = by_type.get("error", [])
    outcomes = by_type.get("answer.completed", []) + by_type.get("answer.cancelled", []) + [e for e in errors if "generation" in e]
    finished = Counter(e["generation"] for e in outcomes)
    prompt_events = [event for event in probes if event["type"] == "prompt"]
    retrieval_events = by_type.get("retrieval.completed", [])
    prompt_correlation = {}
    if len(prompt_events) == len(retrieval_events):
        counts = {retrieval["generation"]: prompt["prompt_tokens"]
                  for retrieval, prompt in zip(retrieval_events, prompt_events)
                  if 0 <= retrieval["unix_s"] - prompt["unix_s"] <= 2}
        for metric in ("firstVisibleMs", "endToEndMs"):
            pairs = [(counts[row["generation"]], row[metric]) for row in latency
                     if row["generation"] in counts and metric in row]
            try:
                coefficient = statistics.correlation(*zip(*pairs)) if len(pairs) > 1 else None
            except statistics.StatisticsError:
                coefficient = None
            prompt_correlation[metric] = {"n": len(pairs), "pearson_r": coefficient}
    summary = {
        "environment": settings, "complete": "windows.end" in by_type and "session.stopped" in by_type,
        "duration_s": duration, "clip_counts": dict(Counter(e["kind"] for e in begins)),
        "extra_clips": sum(r["extra"] for r in clips), "extra_active": sum(r["extra_started_active"] for r in clips),
        "missed_primary_windows": [r for r in clips if r["kind"] != "statement" and not r["detections"]],
        "statement_windows_with_detection": [r for r in clips if r["kind"] == "statement" and r["detections"]],
        "deferred_detections": sum(bool(r["deferred"]) for r in detects),
        "generation_outcomes": dict(Counter(e["type"] for e in outcomes)), "generation_starts": len(starts),
        "missing_outcomes": sorted(starts - finished.keys()), "duplicate_outcomes": sorted(k for k, v in finished.items() if v > 1),
        "errors": errors, "resource_samples": len(resources),
        "processed_audio_events": {"partials": len(partials), "finals": len(finalized), "detections": len(detects)},
        "history": by_type.get("history.summary", []), "ui_state": by_type.get("driver.stopped", []),
        "latency_ms": quantiles, "resources": resource_summary, "prompt_latency_correlation": prompt_correlation,
        "prompt_tokens": probe_stats("prompt", "prompt_tokens"), "snapshot_segments": probe_stats("prompt", "snapshot_segments"),
        "retained_segments": probe_stats("context", "segments"), "retained_transcript_bytes": probe_stats("context", "utf8_bytes"),
        "prompt_methods": list(dict.fromkeys(r["method"] for r in probes if r["type"] == "prompt")),
        "context_windows": list(dict.fromkeys(r["context_window"] for r in probes if r["type"] == "prompt")),
    }
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (directory / "resources.json").write_text(json.dumps(resources, indent=2) + "\n")
    save_csv(directory / "resources.csv", flat_resources)
    save_csv(directory / "latency.csv", [{**r, "period": period(r["unix_s"])} for r in latency])
    save_csv(directory / "clips.csv", [{**r, "period": period(r["unix_s"])} for r in clips])
    save_csv(directory / "prompt-context.csv", [{**r, "period": period(r["unix_s"])} for r in probes])
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    summarize(parser.parse_args().directory)
