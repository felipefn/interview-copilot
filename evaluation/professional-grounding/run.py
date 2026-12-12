"""One local Qwen 9B request per synthetic case, using the production live path."""

import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, aclosing
from pathlib import Path
from time import perf_counter

from interview_copilot.config import Settings
from interview_copilot.live import _run_in_worker
from interview_copilot.llm.client import LLMClient
from interview_copilot.rag.inspection import GenerationInspection, export_inspection
from interview_copilot.rag.live_answer import open_live_answer_session, stream_live_answer
from interview_copilot.transcription.source import TranscriptionEvent

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


async def main():
    os.chdir(ROOT)
    target = HERE / "results"
    target.mkdir(mode=0o700, exist_ok=True)
    cases = [json.loads(line) for line in (HERE / "dataset.jsonl").read_text().splitlines()]
    assert len(cases) == len({case["id"] for case in cases}) == 8
    config = Settings("http://127.0.0.1:1234/v1", "qwen3.5-9b-mlx",
                      os.environ.get("IC_LMSTUDIO_API_KEY", "").strip() or "lm-studio",
                      0, 384, 8, 120, 0, False)
    attempts = target / "attempts.jsonl"
    attempts.touch(mode=0o600)
    for case in cases:
        key = case["id"]
        path = target / f"{key}.json"
        if path.exists():
            continue
        if key in {json.loads(line) for line in attempts.read_text().splitlines()}:
            raise RuntimeError(f"Refusing a second request for {key}")
        with ExitStack() as stack, ThreadPoolExecutor(max_workers=1) as pool:
            try:
                enabled = case.get("candidate", True)
                session = await _run_in_worker(pool, lambda: stack.enter_context(open_live_answer_session(
                    ROOT / "knowledge", config, profile=case["profile"], strategy="bm25", top_k=5, no_rag=False,
                    candidate_path=HERE / "candidate.toml" if enabled else None,
                    job_path=HERE / "job-fictional.md" if enabled else None,
                )))
                assert session.settings.model == config.model
                inspector = GenerationInspection("fixture", key, key, {}, case["profile"], "natural", config.api_key,
                                                 requested_strategy="bm25")
                turn = (TranscriptionEvent("final", "one", case["question"], 0),)
                start = perf_counter()
                prepared = await _run_in_worker(pool, lambda: session.prepare(turn, inspector=inspector))
                assert prepared.prompt.grounding.mode == case["expected"], (
                    key, prepared.prompt.grounding.mode, prepared.prompt.grounding.diagnostics(),
                )
                assert "VACANCY_ONLY_SENTINEL" not in repr(prepared.prompt.messages)
                assert "DRAFT_ONLY_SENTINEL" not in repr(prepared.prompt.messages)
                with attempts.open("a") as log:
                    log.write(json.dumps(key) + "\n")
                client = LLMClient(session.settings)
                try:
                    async with aclosing(stream_live_answer(prepared, client, start, None, inspector=inspector)) as stream:
                        async for _ in stream:
                            pass
                    inspector.status = "completed"
                finally:
                    await client.aclose()
                export_inspection(path, inspector.to_json())
                print(key, prepared.prompt.grounding.mode, flush=True)
            finally:
                await _run_in_worker(pool, stack.close)


if __name__ == "__main__":
    asyncio.run(main())
