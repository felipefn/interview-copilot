"""Run a 20-request blind-ready comparison using the production live pipeline."""

import asyncio
import json
import os
import re
import subprocess
from collections import Counter
from contextlib import ExitStack, aclosing
from pathlib import Path
from time import perf_counter

import httpx2

from interview_copilot.adaptive_question import AnswerStyle
from interview_copilot.config import Settings
from interview_copilot.llm.client import LLMClient
from interview_copilot.rag.inspection import GenerationInspection, export_inspection, observe
from interview_copilot.rag.live_answer import LiveAnswerSession, stream_live_answer
from interview_copilot.rag.professional import load_candidate
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.retrieval import DEFAULT_TOP_K
from interview_copilot.rag.search import ingest_technical_knowledge, open_retrieval_session
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime, token_runtime
from interview_copilot.question_understanding import DEFAULT_VOCABULARY, TechnicalVocabulary
from interview_copilot.transcription.source import TranscriptionEvent

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL_KEYS = {"9b": "qwen3.5-9b-mlx", "27b": "qwen/qwen3.8-27b"}
BASE = "http://127.0.0.1:1234"
WINDOW = 8192
OUTPUT = 384


def write(path, value):
    export_inspection(path, json.dumps(value, indent=2, ensure_ascii=False))


def command(*args):
    return subprocess.check_output(args, text=True, timeout=100).strip()


def snapshot():
    vm = command("vm_stat")
    pages = {k: int(v) for k, v in re.findall(r"^([^:\n]+):\s+(\d+)\.", vm, re.M)}
    pressure = command("memory_pressure", "-Q")
    worker = []
    for line in command("ps", "-axo", "pid=,rss=,comm=").splitlines():
        fields = line.strip().split(maxsplit=2)
        if len(fields) == 3 and re.search(r"llmworker|llm_worker|llm-engine", fields[2], re.I):
            worker.append({"pid": int(fields[0]), "rss_kib": int(fields[1])})
    return {"page_bytes": int(re.search(r"page size of (\d+)", vm)[1]), "pages": pages,
            "free_percent": int(re.search(r"free percentage: (\d+)%", pressure)[1]),
            "swap": command("sysctl", "-n", "vm.swapusage"), "workers": worker,
            "system_pressure": subprocess.run(
                ["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True, text=True,
            ).stdout.strip() or None}


class ObservedClient(LLMClient):
    metrics = None

    async def astream_messages(self, messages, metrics):
        self.metrics = metrics
        async with aclosing(super().astream_messages(messages, metrics)) as stream:
            async for delta in stream:
                yield delta


async def monitor(samples):
    while True:
        samples.append(await asyncio.to_thread(snapshot))
        await asyncio.sleep(0.7)


def prepare(case, settings, resources):
    root = ROOT / "knowledge"
    profile = load_profiles(root)[case["profile"]]
    tech = resources.enter_context(open_retrieval_session(
        ingest_technical_knowledge(root, profile=profile.id), profile=profile.id,
        strategy="bm25", settings=settings,
    ))
    verified = case["group"] == "professional_confirmed"
    candidate = load_candidate(HERE.parent / "technical-regression/candidate-fixture.toml") if verified else None
    return LiveAnswerSession(
        settings, profile, TokenRuntime(EstimatedTokenCounter(), WINDOW, settings.model),
        lambda query: tech.search(query, top_k=DEFAULT_TOP_K), candidate=candidate,
        vocabulary=TechnicalVocabulary.load(DEFAULT_VOCABULARY, profile), style=AnswerStyle(case["style"]),
    )


async def batch(label, cases, destination, config, baseline):
    settings = Settings(BASE + "/v1", MODEL_KEYS[label], config, 0, OUTPUT, 8, 120, 0, label == "27b")
    with ExitStack() as stack:
        runtime = stack.enter_context(token_runtime(settings, window_cap=WINDOW, estimate_bytes_per_token=4))
        if runtime.counter.method.startswith("estimate"):
            raise RuntimeError("The live tokenizer must be available for both models.")
        client = ObservedClient(settings)
        try:
            for index, case in enumerate(cases, 1):
                started_at = perf_counter()
                qid = case["id"]
                inspector = GenerationInspection("comparison", qid, f"{label}-{qid}", {}, case["profile"],
                                                 case["style"], config, requested_strategy="bm25")
                with ExitStack() as resources:
                    session = prepare(case, settings, resources)
                    turn = (TranscriptionEvent("final", "fixture", case["question"], 0),)
                    prepared = session.prepare(turn, inspector=inspector)
                payload = {"question": prepared.question, "messages": prepared.prompt.messages,
                           "technical": prepared.prompt.technical.block if prepared.prompt.technical else None,
                           "professional": prepared.prompt.professional.block if prepared.prompt.professional else None}
                if label == "9b":
                    baseline[qid] = payload
                elif payload != baseline[qid]:
                    raise RuntimeError(f"Unpaired prompt for {qid}")
                with observe(inspector):
                    exact_prompt_tokens = runtime.counter.count_messages(prepared.prompt.messages)
                exact_technical_tokens = runtime.counter.count_text(payload["technical"] or "")
                if exact_prompt_tokens + OUTPUT > WINDOW or exact_technical_tokens > 1500:
                    raise RuntimeError(f"Exact token budget exceeded in {qid}")
                inspector.prompt["rendered_prompt"] = inspector.renderings[-1][1]
                inspector.prompt["rendered_prompt_source"] = "local_sdk_template_for_exact_messages"
                samples = [snapshot()]
                task = asyncio.create_task(monitor(samples))
                error = None
                attempts = destination / "attempts.jsonl"
                if len(attempts.read_text().splitlines()) >= 20:
                    raise RuntimeError("Generation request ceiling reached")
                with attempts.open("a") as log:
                    log.write(json.dumps({"model": label, "case": qid}) + "\n")
                try:
                    async with aclosing(stream_live_answer(prepared, client, started_at, None, inspector=inspector)) as stream:
                        async for _ in stream:
                            pass
                    inspector.status = "completed"
                except Exception as exc:
                    inspector.status = "failed"
                    error = type(exc).__name__
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                samples.append(snapshot())
                metrics = client.metrics
                # A warm run still includes the first post-load request. Separate it in analysis.
                record = json.loads(inspector.to_json())
                record["evaluation"] = {
                    "case": qid, "order": index, "first_after_load": index == 1, "error": error,
                    "exact_sdk_input_tokens": exact_prompt_tokens, "exact_technical_tokens": exact_technical_tokens,
                    "reasoning_event_observed": metrics.reasoning is not None, "inline_thinking_filtered": metrics.inline_thinking_filtered,
                    "load_event_seconds": metrics.model_load,
                    "server_wall_seconds": metrics.total, "wire_first_visible_seconds": metrics.visible,
                    "memory_samples": samples,
                }
                write(destination / f"{label}--{qid}.json", record)
                print(f"{label} {index}/10 {qid} {record['status']}", flush=True)
        finally:
            await client.aclose()


async def run():
    os.chdir(ROOT)
    destination = HERE / "results"
    destination.mkdir(mode=0o700)
    (destination / "attempts.jsonl").touch(mode=0o600)
    config = os.environ.get("IC_LMSTUDIO_API_KEY", "").strip() or "lm-studio"
    cases = [json.loads(row) for row in (HERE / "dataset.jsonl").read_text().splitlines()]
    assert len(cases) == len({case["id"] for case in cases}) == 10
    assert {case["split"] for case in cases} <= {"dev", "known", "development"}
    assert Counter(case["group"] for case in cases) == {
        "mobile": 4, "ai": 2, "hybrid": 2, "professional_confirmed": 1, "professional_empty": 1,
    }
    with httpx2.Client(base_url=BASE + "/api/v1/", headers={"Authorization": f"Bearer {config}"},
                       trust_env=False, timeout=10) as api:
        def catalog():
            response = api.get("models")
            response.raise_for_status()
            return response.json()["models"]

        initial = catalog()
        active = [instance for model in initial for instance in model["loaded_instances"]]
        installed = {model["key"] for model in initial}
        assert set(MODEL_KEYS.values()) <= installed
        assert [instance["id"] for instance in active] == [MODEL_KEYS["9b"]]
        write(HERE / "model-config.json", {"initial_catalog": initial, "context_window": WINDOW, "temperature": 0,
            "output_limit": OUTPUT, "backend": "native", "parallel": 1, "api_reasoning_off": ["27b"],
            "local_template_reasoning_off": ["9b"], "host": command("sysctl", "-n", "machdep.cpu.brand_string"),
            "ram_bytes": int(command("sysctl", "-n", "hw.memsize")), "os": command("sw_vers")})
        baseline = {}
        original_model = active[0]
        running = None
        command("lms", "unload", original_model["id"])
        try:
            for label, model in MODEL_KEYS.items():
                unloaded = snapshot()
                start = perf_counter()
                running = model
                output = command("lms", "load", model, "--identifier", model, "--context-length", str(WINDOW),
                                 "--parallel", "1", "--no-speculative-draft-mtp", "--yes")
                load_seconds = perf_counter() - start
                current = catalog()
                instances = [instance for entry in current for instance in entry["loaded_instances"]]
                if (len(instances) != 1 or instances[0]["id"] != model
                        or instances[0]["config"].get("context_length") != WINDOW
                        or instances[0]["config"].get("parallel") != 1):
                    raise RuntimeError("Unexpected loaded configuration")
                write(destination / f"load-{label}.json", {"wall_seconds": load_seconds, "cli": output,
                                                           "catalog": current, "before": unloaded, "after": snapshot()})
                print(f"{label} loaded in {load_seconds:.2f} s", flush=True)
                await batch(label, cases if label == "9b" else list(reversed(cases)), destination, config, baseline)
                command("lms", "unload", model)
                running = None
        finally:
            if running and any(instance["id"] == running for entry in catalog() for instance in entry["loaded_instances"]):
                command("lms", "unload", running)
            def matches_original(models):
                return any(
                    instance["id"] == original_model["id"] and instance["engine"] == original_model["engine"]
                    and instance["config"] == original_model["config"]
                    for entry in models for instance in entry["loaded_instances"]
                )

            if matches_original(catalog()):
                restored = "The original configuration was already loaded."
            else:
                try:
                    restored = command("lms", "load", original_model["id"], "--identifier", original_model["id"],
                                       "--context-length", str(original_model["config"]["context_length"]),
                                       "--parallel", str(original_model["config"]["parallel"]), "--yes")
                except subprocess.CalledProcessError:
                    if not matches_original(catalog()):
                        raise
                    restored = "The original configuration became available during restoration."
            restored_catalog = catalog()
            if not matches_original(restored_catalog):
                raise RuntimeError("The original configuration could not be verified")
            write(destination / "restored.json", {"cli": restored, "catalog": restored_catalog})



if __name__ == "__main__":
    asyncio.run(run())
