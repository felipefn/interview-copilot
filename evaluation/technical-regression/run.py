"""Run the frozen technical regression sample against the existing local live pipeline."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, aclosing, nullcontext
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx2

from interview_copilot.config import Settings
from interview_copilot.live import _run_in_worker
from interview_copilot.llm.client import LLMClient
from interview_copilot.rag.inspection import GenerationInspection, export_inspection
from interview_copilot.rag.live_answer import open_live_answer_session, stream_live_answer
from interview_copilot.rag.retrieval import DEFAULT_TOP_K, SearchHit
from interview_copilot.rag.search import ingest_technical_knowledge
from interview_copilot.transcription.source import TranscriptionEvent

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL = "qwen3.5-9b-mlx"
ENDPOINT = "http://127.0.0.1:1234/v1"
PRIOR = ROOT / "evaluation/answer-inspector/results"


def dataset() -> dict[str, dict]:
    cases = [json.loads(line) for line in (HERE / "dataset.jsonl").read_text().splitlines()]
    assert len({item["id"] for item in cases}) == len(cases)
    return {item["id"]: item for item in cases}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def settings() -> Settings:
    return Settings(ENDPOINT, MODEL, os.environ.get("IC_LMSTUDIO_API_KEY", "").strip() or "lm-studio",
                    0, 384, 5, 120, 0, False)


def assert_model_ready(config: Settings) -> None:
    response = httpx2.get("http://127.0.0.1:1234/api/v1/models", timeout=5, trust_env=False,
                          headers={"Authorization": f"Bearer {config.api_key}"})
    if response.status_code != 200:
        raise SystemExit(f"Local model catalog returned HTTP {response.status_code}")
    models = response.json()["models"]
    if not any(instance["id"] == MODEL and instance["config"]["context_length"] == 8192
               for item in models for instance in item["loaded_instances"]):
        raise SystemExit("Load the installed qwen3.5-9b-mlx instance with context length 8192 first.")


def scheduled(cases: dict[str, dict], plan: dict) -> list[tuple[str, str]]:
    work = [(case_id, mode) for case_id, order in plan["core_conditions"].items() for mode in order]
    for case in cases.values():
        case_id = case["id"]
        if case["split"] == "reserved" or case_id in plan["reused"] or case["mode"] == "fixture-plus-existing":
            continue
        variant = ("adaptive-verified-fixture"
                   if case["expected_technical_evidence"] == "professional-conditional" else None)
        work.append((case_id, variant or "adaptive"))
        if case_id == "tr-professional":
            work.append((case_id, "adaptive-no-professional"))
    return work


def manual_hits(case: dict, selectors: list[list[str]]) -> tuple[SearchHit, ...]:
    chunks = ingest_technical_knowledge(ROOT / "knowledge", profile=case["profile"]).chunks
    selected = []
    for path, heading in selectors:
        matches = [chunk for chunk in chunks if chunk.path == path and chunk.section.endswith(" > " + heading)]
        if len(matches) != 1:
            raise ValueError(f"{path} / {heading} has {len(matches)} matching chunks")
        # No rank score exists for a manually supplied chunk. The placeholder stays out of exports.
        selected.append(SearchHit(matches[0], 0.0))
    return tuple(selected)


async def generate(case: dict, mode: str, plan: dict, config: Settings) -> dict:
    case_id, profile = case["id"], case["profile"]
    # BM25 is the Mobile baseline and keeps the optional dev cases embedding-free.
    strategy = "bm25"
    if mode == "adaptive-verified-fixture":
        candidate = HERE / "candidate-fixture.toml"
    elif mode == "adaptive-no-professional":
        candidate = None
    else:
        candidate = ROOT / "professional/examples/candidate-fictional.toml"
    no_rag = mode == "no-rag"
    job = ROOT / "evaluation/stability/job-fictional.md" if candidate else None
    supplied = manual_hits(case, plan["manual_sections"][case_id]) if mode == "manual" else ()
    with ExitStack() as resources, ThreadPoolExecutor(max_workers=1) as pool:
        session = await _run_in_worker(pool, lambda: resources.enter_context(open_live_answer_session(
            ROOT / "knowledge", config, profile=profile, strategy=strategy, top_k=DEFAULT_TOP_K,
            no_rag=no_rag, candidate_path=candidate, job_path=job,
        )))
        try:
            if session.runtime.context_window != 8192 or session.settings.model != MODEL:
                raise RuntimeError("The live runtime changed the expected instance or context window")
            inspector = GenerationInspection(uuid4().hex, case_id, uuid4().hex,
                                             {"original": case["question"], "classification": None,
                                              "estimated_complexity": None, "origin": "manual", "segment_ids": ["fixture"]},
                                             profile, "natural", config.api_key,
                                             requested_strategy="disabled" if no_rag else strategy)
            snapshot = (TranscriptionEvent("final", "fixture", case["question"], 0),)
            started = perf_counter()
            # The override is local to this evaluation. Search still runs and is inspected.
            def prepare():
                control = (patch("interview_copilot.rag.live_answer.select_evidence", return_value=supplied)
                           if supplied else nullcontext())
                with control:
                    return session.prepare(snapshot, inspector=inspector)

            prepared = await _run_in_worker(pool, prepare)
            if prepared.prompt.runtime.counter.method.startswith("estimate"):
                raise RuntimeError("Exact token counting is required for comparison with the prior matrix")
            client = LLMClient(session.settings)
            try:
                async with aclosing(stream_live_answer(prepared, client, started, None, inspector=inspector)) as stream:
                    streamed = "".join([piece async for piece in stream])
            finally:
                await client.aclose()
        finally:
            await _run_in_worker(pool, resources.close)
        inspector.status = "completed"
        detail = json.loads(inspector.to_json())
        assert detail["output"]["processed_text"] == streamed
        assert detail["model"]["reported_model"] == MODEL
        detail["evaluation"] = {
            "case_id": case_id, "condition": mode,
            "professional_fixture": candidate.relative_to(ROOT).as_posix() if candidate else None,
            "manual_context": [
                {"id": hit.chunk.id, "path": hit.chunk.path, "section": hit.chunk.section, "selected_rank": rank}
                for rank, hit in enumerate(supplied, 1)
            ],
            "included": [
                {"id": e.chunk.id, "label": e.label, "path": e.chunk.path, "section": e.chunk.section,
                 "text": e.text, "partial": e.partial}
                for e in prepared.prompt.technical.entries
            ] if prepared.prompt.technical else [],
        }
        if supplied:
            assert {item["id"] for item in detail["evaluation"]["included"]} == {hit.chunk.id for hit in supplied}
        return detail


async def run(output: Path) -> None:
    os.chdir(ROOT)
    cases = dataset()
    plan = json.loads((HERE / "PLAN.json").read_bytes())
    work = scheduled(cases, plan)
    assert len(work) <= min(30, plan["max_new_generations"])
    assert all(cases[case_id]["split"] != "reserved" for case_id, _ in work)
    config = settings()
    assert_model_ready(config)
    output.mkdir(mode=0o700, parents=True)
    records = []
    for case_id, prior_number in plan["reused"].items():
        for prior_mode, mode in (("rag", "prior-adaptive"), ("no-rag", "prior-no-rag")):
            path = PRIOR / f"q{prior_number:02d}-{prior_mode}.json"
            value = json.loads(path.read_bytes())
            assert value["question"]["original"] == cases[case_id]["question"]
            assert value["model"]["reported_model"] == MODEL and value["model"]["temperature"] == 0
            assert value["model"]["max_output_tokens"] == 384 and value["model"]["reasoning_policy"] == "backend_default"
            assert value["tokens"]["context_window"] == 8192 and value["answer_style"] == "natural"
            records.append({"id": f"{case_id}--{mode}", "case_id": case_id, "condition": mode,
                            "origin": "prior", "artifact": path.relative_to(ROOT).as_posix(), "sha256": digest(path)})
    for index, (case_id, mode) in enumerate(work, start=1):
        try:
            async with asyncio.timeout(100):
                report = await generate(cases[case_id], mode, plan, config)
        except Exception as error:
            raise RuntimeError(f"Generation {index} ({case_id}, {mode}) failed") from error
        name = f"{case_id}--{mode}"
        path = output / f"{name}.json"
        export_inspection(path, json.dumps(report, ensure_ascii=False))
        records.append({"id": name, "case_id": case_id, "condition": mode, "origin": "new",
                        "order": index, "artifact": path.name, "sha256": digest(path)})
        print(f"{index}/{len(work)} {name}", flush=True)
    manifest = {
        "state": "completed", "new_generations": len(work), "reused_generations": len(records) - len(work),
        "production_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "inputs_sha256": {name: digest(HERE / name) for name in
                          ("dataset.jsonl", "RUBRICS.md", "PLAN.json", "candidate-fixture.toml")},
        "reserved": [case["id"] for case in cases.values() if case["split"] == "reserved"],
        "records": records,
    }
    export_inspection(output / "manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for generated reports")
    asyncio.run(run(parser.parse_args().output.resolve()))
