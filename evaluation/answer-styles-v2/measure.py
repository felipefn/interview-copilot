"""Summarize text length, Markdown, and backend timings without generating answers."""

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "adaptive-rag-v2" / "results"


def summarize(path):
    report = json.loads(path.read_text())
    text = report["output"]["processed_text"].strip()
    bullets = [line for line in text.splitlines() if line.startswith("- ")]
    def words(passage):
        return len(re.findall(r"\b[\w]+(?:[’'-][\w]+)*\b", passage))
    return {
        "words": words(text), "bullets": len(bullets),
        "bold_bullets": sum(bool(re.search(r"\*\*[^*]+\*\*", line)) for line in bullets),
        "max_bullet_words": max(map(words, bullets), default=0),
        "input_tokens": report["tokens"]["input"]["tokens"],
        "output_tokens": report["tokens"]["output"]["tokens"],
        "first_visible_ms": round(report["latency_ms"]["first_visible"]),
        "end_to_end_ms": round(report["latency_ms"]["end_to_end"]),
    }


if __name__ == "__main__":
    matrix = {}
    manifest = json.loads((HERE / "results/manifest.json").read_text())
    follow_up = json.loads((HERE / "results/follow-up.json").read_text())
    for name in manifest["records"] + follow_up["records"]:
        path = HERE / "results" / name
        report = json.loads(path.read_text())
        baseline = OLD / (report["evaluation"]["case_id"] + ".json")
        earlier = json.loads(baseline.read_text())
        assert earlier["evaluation"]["included"] == report["evaluation"]["included"]
        assert earlier["retrieval"]["professional_records_included"] == report["retrieval"]["professional_records_included"]
        for key in ("reported_model", "backend", "temperature", "max_output_tokens", "reasoning_policy", "chat_template_kwargs"):
            assert earlier["model"][key] == report["model"][key]
        assert report["tokens"]["context_window"] == earlier["tokens"]["context_window"]
        matrix[baseline.stem + "--historical-natural--C1"] = summarize(baseline)
        matrix[path.stem] = summarize(path)
    print(json.dumps(matrix, indent=2))
