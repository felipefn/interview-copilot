"""Generate eight V2 answers using the frozen local technical-regression protocol."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGRESSION = HERE.parent / "technical-regression"
sys.path.insert(0, str(REGRESSION))

from run import ROOT, assert_model_ready, dataset, digest, generate, settings
from interview_copilot.rag.inspection import export_inspection

BASELINE = {
    "tr-channels": "adaptive",
    "tr-payments": "adaptive",
    "tr-ui-jank": "adaptive",
    "tr-widgets": "adaptive",
    "tr-dart-build": "prior-adaptive",
    "tr-migration": "prior-adaptive",
    "dev-ai-paraphrase-split": "adaptive",
    "dev-hybrid-verified-disconnect": "adaptive-verified-fixture",
}
MODEL_KEYS = ("reported_model", "backend", "temperature", "max_output_tokens", "reasoning",
              "reasoning_policy", "chat_template_kwargs")


def save(path, data):
    export_inspection(path, json.dumps(data, ensure_ascii=False, indent=2))


async def run():
    os.chdir(ROOT)
    cases = dataset()
    reserved = [case["id"] for case in cases.values() if case["split"] == "reserved"]
    assert len(BASELINE) == 8 and not (set(BASELINE) & set(reserved))
    previous = json.loads((REGRESSION / "results/manifest.json").read_text())
    output = HERE / "results"
    output.mkdir(mode=0o700, exist_ok=True)
    records = []
    config = settings()
    assert_model_ready(config)
    for index, (case_id, prior_mode) in enumerate(BASELINE.items(), 1):
        previous_record = next(item for item in previous["records"]
                               if item["case_id"] == case_id and item["condition"] == prior_mode)
        prior = (ROOT if previous_record["origin"] == "prior" else REGRESSION / "results") / previous_record["artifact"]
        assert previous_record["sha256"] == digest(prior)
        baseline = json.loads(prior.read_text())
        mode = "adaptive-verified-fixture" if prior_mode == "adaptive-verified-fixture" else "adaptive"
        destination = output / f"{case_id}.json"
        if destination.exists():
            raise SystemExit(f"Existing generation artifact: {destination.name}")
        async with asyncio.timeout(100):
            result = await generate(cases[case_id], mode, {}, config)
        assert result["retrieval"]["decision"]["policy"] == "adaptive_v2"
        assert result["retrieval"]["requested_strategy"] == baseline["retrieval"]["requested_strategy"] == "bm25"
        assert result["question"]["original"] == baseline["question"]["original"] == cases[case_id]["question"]
        assert all(result[key] == baseline[key] for key in ("profile", "answer_style"))
        assert all(result["model"][key] == baseline["model"][key] for key in MODEL_KEYS)
        assert result["tokens"]["context_window"] == baseline["tokens"]["context_window"] == 8192
        assert result["retrieval"]["professional_records_included"] == baseline["retrieval"]["professional_records_included"]
        save(destination, result)
        records.append({
            "case_id": case_id, "v1": prior.relative_to(ROOT).as_posix(), "v1_sha256": digest(prior),
            "v2": destination.name, "v2_sha256": digest(destination),
        })
        print(f"{index}/{len(BASELINE)} {case_id}", flush=True)
    save(output / "manifest.json", {"new_generations": len(records), "reused_generations": len(records),
                                    "reserved_not_run": reserved, "records": records})


if __name__ == "__main__":
    asyncio.run(run())
