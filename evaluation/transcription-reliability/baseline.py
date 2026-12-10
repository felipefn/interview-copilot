"""Extract evidence from the original run without writing to that directory."""
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2] / "evaluation/stability"
RUN = ROOT / "runs/audio-60m"


def reconstruct():
    baseline = [ROOT / "REPORT.md", *(RUN / name for name in (
        "summary.json", "events.jsonl", "latency.csv", "resources.csv"
    ))]
    events = [json.loads(line) for line in baseline[2].read_text().splitlines()]
    summary = json.loads(baseline[1].read_text())
    with baseline[3].open() as file:
        durations = {row["generation"]: row["endToEndMs"] for row in csv.DictReader(file)}
    with baseline[4].open() as file:
        samples = list(csv.DictReader(file))
    start = next(e["unix_s"] for e in events if e["type"] == "windows.begin")
    takes = {}
    for e in events:
        generation = e.get("generation")
        if not generation:
            continue
        take = takes.setdefault(generation, {})
        if e["type"] in ("answer.started", "answer.completed", "answer.cancelled", "error"):
            take[e["type"]] = e["unix_s"]
    cases = []
    for missed in summary["missed_primary_windows"]:
        slot = missed["slot"]
        primary = [e for e in events if e["slot"] == slot and e.get("clip") == "primary"]
        begin, end = [e["unix_s"] for e in primary]
        boundary = next(e["unix_s"] for e in events if
                        (e["slot"] == slot + 1 and e["type"] == "clip.begin") or e["type"] == "windows.end")
        traces = [e for e in events if e.get("segment") and e["type"].startswith("transcription.")]
        before = [e for e in traces if e["unix_s"] < begin][-1]
        after = next((e for e in traces if e["unix_s"] >= end), None)
        after_final = next((e for e in traces if e["unix_s"] >= end and e["type"] == "transcription.final"), None)
        nearby = [e for e in events if e["slot"] in (slot-1, slot, slot+1)
                  and e["type"] in ("answer.started", "answer.completed", "answer.cancelled", "scenario.cancel", "error", "session.stopped")]
        def slim(e):
            if e is None:
                return None
            return {key: value for key, value in e.items() if key != "unix_s"} | {"relative_s": e["unix_s"] - start}
        fields = ("python_pids", "python_rss_kib", "python_cpu_pct", "swift_capture_pids", "swift_capture_rss_kib",
                  "swift_capture_cpu_pct", "lm_studio_pids", "lm_studio_rss_kib", "lm_studio_cpu_pct",
                  "memory_free_pct", "vm_pageouts", "processes_visible")
        selected = [s for s in samples if begin - 16 < float(s["unix_s"]) <= end + 16]
        cases.append({
            "clip": slot + 1, "slot": slot, "category": missed["kind"],
            "begin_s": begin - start, "end_s": end - start, "interval_s": end - begin,
            "no_transcript_until_s": boundary - start,
            "transcript_events_in_interval": sum(begin <= e["unix_s"] < boundary for e in traces),
            "last_transcript_before": slim(before), "first_transcript_after": slim(after),
            "first_final_after": slim(after_final),
            "overlapping_generations": [key for key, stages in takes.items() if
                stages["answer.started"] < end and max(stages.values()) > begin],
            "nearby_generation_events": [slim(e) | {"end_to_end_ms_csv": durations.get(e.get("generation"))} for e in nearby],
            "resource_samples": [{"relative_s": float(s["unix_s"]) - start, **{k: s[k] for k in fields}} for s in selected],
        })
    return {
        "original_sha256": {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in baseline},
        "cases": cases,
    }


if __name__ == "__main__":
    json.dump(reconstruct(), sys.stdout, indent=2)
    print()
