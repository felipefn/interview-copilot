"""Validate the paired experiment, export blind review, and summarize performance."""

import hashlib
import json
import math
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def key(case, model):
    return hashlib.sha256(f"local-comparison-v1:{case}:{model}".encode()).hexdigest()[:10]


def percentile(values):
    if not values:
        return None
    values = sorted(values)
    return {"n": len(values), "p50": round(median(values), 3),
            "p95_nearest_rank": round(values[math.ceil(0.95 * len(values)) - 1], 3)}


def occupied_gib(sample):
    fields = ("Pages active", "Pages wired down", "Pages occupied by compressor")
    return sum(sample["pages"][field] for field in fields) * sample["page_bytes"] / (1024 ** 3)


def inference_stats(records):
    series = {key: [] for key in ("first_visible_ms", "end_to_end_ms", "input_tokens", "output_tokens",
                                  "output_tokens_per_second", "peak_active_wired_compressed_gib",
                                  "peak_worker_rss_gib", "min_free_percent")}
    pressure = set()
    for record in records:
        if record["status"] != "completed":
            continue
        ev = record["evaluation"]
        timing = record["latency_ms"]
        tokens = record["tokens"]
        samples = ev["memory_samples"]
        for field in ("first_visible", "end_to_end"):
            series[field + "_ms"].append(timing[field])
        for kind in ("input", "output"):
            series[kind + "_tokens"].append(tokens[kind]["tokens"])
        seconds = ev["server_wall_seconds"] - ev["wire_first_visible_seconds"]
        if seconds > 0:
            series["output_tokens_per_second"].append((tokens["output"]["tokens"] - 1) / seconds)
        series["peak_active_wired_compressed_gib"].append(max(map(occupied_gib, samples)))
        rss = [sum(w["rss_kib"] for w in s["workers"]) / (1024 ** 2) for s in samples if s["workers"]]
        if rss:
            series["peak_worker_rss_gib"].append(max(rss))
        series["min_free_percent"].append(min(sample["free_percent"] for sample in samples))
        pressure.update(sample["system_pressure"] for sample in samples if sample["system_pressure"])
    return {name: percentile(values) for name, values in series.items()} | {"system_pressure_levels": sorted(pressure)}


def main():
    dataset = [json.loads(line) for line in (HERE / "dataset.jsonl").read_text().splitlines()]
    receipt = [json.loads(line) for line in (RESULTS / "attempts.jsonl").read_text().splitlines()]
    assert len(receipt) == len({(i["case"], i["model"]) for i in receipt}) == 20
    results = {model: [] for model in ("9b", "27b")}
    comparison = []
    blind = []
    mapping = {}
    for case in dataset:
        paths = {model: RESULTS / f"{model}--{case['id']}.json" for model in results}
        pair = {model: read(path) for model, path in paths.items()}
        a, b = pair.values()
        pfields = ("messages", "technical_context", "professional_context")
        assert all(a["prompt"][field] == b["prompt"][field] for field in pfields)
        assert all(a["question"][field] == b["question"][field] for field in ("original", "interpreted"))
        assert a["answer_style"] == b["answer_style"] == case["style"]
        assert a["english_level"] == b["english_level"] == case["english_level"]
        assert a["technical_depth"] == b["technical_depth"] == case["technical_depth"]
        assert a["model"]["temperature"] == b["model"]["temperature"] == 0
        assert a["model"]["max_output_tokens"] == b["model"]["max_output_tokens"] == 384
        assert a["tokens"]["context_window"] == b["tokens"]["context_window"] == 8192
        comparison.append({"case": case["id"], "common_messages_sha256": hashlib.sha256(
            json.dumps(a["prompt"]["messages"], ensure_ascii=False).encode()).hexdigest(),
            "sdk_rendered_prompts_identical": a["prompt"]["rendered_prompt"] == b["prompt"]["rendered_prompt"],
            "literally_equal_prompt_input": a["prompt"].get("request_input") == b["prompt"].get("request_input")})
        for model, record in pair.items():
            results[model].append(record)
            ident = key(case["id"], model)
            mapping[ident] = {"model": model, "case": case["id"], "artifact": paths[model].name}
            blind.append({
                "id": ident, "case": case,
                "technical_context": record["prompt"]["technical_context"],
                "professional_context": record["prompt"]["professional_context"],
                "status": record["status"], "text": record["output"]["processed_text"],
            })
    (HERE / "blind-review.jsonl").write_text("".join(
        json.dumps(item, ensure_ascii=False) + "\n" for item in sorted(blind, key=lambda x: x["id"])
    ))
    write(HERE / "review-key.json", mapping)
    write(HERE / "pair-checks.json", comparison)
    performance = {}
    for model, records in results.items():
        load = read(RESULTS / f"load-{model}.json")
        first = next(record for record in records if record["evaluation"]["first_after_load"])
        performance[model] = {
            "load_wall_seconds": load["wall_seconds"], "memory_before_load": occupied_gib(load["before"]),
            "memory_after_load": occupied_gib(load["after"]),
            "remaining_warm": inference_stats([r for r in records if r is not first]),
            "first_after_load": inference_stats([first]),
            "all": inference_stats(records),
            "reasoning_tokens": [r["tokens"].get("reasoning", {}).get("tokens") for r in records],
            "reasoning_events": sum(r["evaluation"]["reasoning_event_observed"] for r in records),
            "inline_thinking_filtered": sum(r["evaluation"]["inline_thinking_filtered"] for r in records),
            "model_load_events": sum(r["evaluation"]["load_event_seconds"] is not None for r in records),
        }
    rss_file = RESULTS / "daemon-rss.jsonl"
    if rss_file.exists():
        rss_samples = [json.loads(line) for line in rss_file.read_text().splitlines()]
        for model in results:
            peaks = {}
            for sample in rss_samples:
                if sample["model"] == model and sample["processes"]:
                    case = sample["case"]
                    rss = sum(process["rss_kib"] for process in sample["processes"]) / (1024 ** 2)
                    peaks[case] = max(peaks.get(case, 0), rss)
            performance[model]["supplemental_daemon_rss_gib"] = percentile(list(peaks.values()))
            performance[model]["supplemental_daemon_cases"] = sorted(peaks)
    write(HERE / "performance.json", performance)


if __name__ == "__main__":
    main()
