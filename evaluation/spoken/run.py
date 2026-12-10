"""Capture complete answers and evidence from one local-model comparison run."""

import argparse
import asyncio
import json
import re
from contextlib import aclosing
from pathlib import Path
from time import perf_counter

from interview_copilot.config import Settings
from interview_copilot.llm.client import LLMClient
from interview_copilot.rag.live_answer import open_live_answer_session, stream_live_answer
from interview_copilot.transcription.source import TranscriptionEvent

ROOT = Path(__file__).parent


async def run(output: Path) -> None:
    cases = [
        json.loads(line)
        for file in ("questions.jsonl", "controls.jsonl")
        for line in (ROOT / file).read_text(encoding="utf-8").splitlines()
    ]
    with open_live_answer_session(
        Path("knowledge"), Settings.from_env(), profile="mobile", strategy="bm25", top_k=5,
        no_rag=False, candidate_path=None, job_path=None,
    ) as session:
        client = LLMClient(session.settings)
        try:
            with output.open("w", encoding="utf-8") as file:
                for case in cases:
                    started = perf_counter()
                    prepared = session.prepare((TranscriptionEvent("final", "1", case["question"], 0),))
                    pieces = []
                    timings = []
                    async with aclosing(stream_live_answer(
                        prepared, client, started, None, on_timing=timings.append,
                    )) as stream:
                        async for piece in stream:
                            pieces.append(piece)
                    answer = "".join(pieces)
                    timing, = timings
                    technical = prepared.prompt.technical
                    result = {
                        "id": case["id"], "question": case["question"], "answer": answer,
                        "words": len(re.findall(r"\b[\w’-]+\b", answer)),
                        "first_content_ms": round(timing.first_visible_ms, 1),
                        "generation_ms": round(timing.generation_ms, 1),
                        "total_ms": round(timing.end_to_end_ms, 1),
                        "used": [
                            {"chunk_id": entry.chunk.id, "section": entry.chunk.section, "text": entry.text}
                            for entry in technical.entries
                        ] if technical else [],
                    }
                    print(json.dumps(result, ensure_ascii=False), file=file, flush=True)
                    print(result["id"], result["words"], result["total_ms"], flush=True)
        finally:
            await client.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    asyncio.run(run(parser.parse_args().output))
