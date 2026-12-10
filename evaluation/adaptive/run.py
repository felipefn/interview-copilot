"""Run the small live-answer comparison against the configured local LM Studio."""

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

async def run() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--style', choices=('natural', 'talking-points', 'detailed'))
    parser.add_argument('--case', action='append')
    args = parser.parse_args()
    options = {}
    if args.style is not None:
        from interview_copilot.adaptive_question import AnswerStyle

        options['style'] = AnswerStyle(args.style)
    questions = [json.loads(line) for line in Path("evaluation/adaptive/questions.jsonl").read_text().splitlines()]
    with open_live_answer_session(Path("knowledge"), Settings.from_env(), profile="mobile", strategy="bm25", top_k=5,
                                  no_rag=False, candidate_path=None, job_path=None, **options) as session:
        client = LLMClient(session.settings)
        try:
            with args.output.open("w", encoding="utf-8") as out:
                for case in questions:
                    if args.case and case["id"] not in args.case:
                        continue
                    started = perf_counter()
                    prepared = session.prepare((TranscriptionEvent("final", "1", case["question"], 0),))
                    pieces = []
                    first_ms = None
                    async with aclosing(stream_live_answer(prepared, client, started, None)) as stream:
                        async for piece in stream:
                            if first_ms is None and piece.strip():
                                first_ms = (perf_counter() - started) * 1000
                            pieces.append(piece)
                    answer = "".join(pieces).strip()
                    doc = dict(id=case["id"], text=answer, words=len(re.findall(r"\b[\w’-]+\b", answer)),
                               first_visible_ms=round(first_ms, 1), total_ms=round((perf_counter()-started)*1000, 1),
                               retrieved=[dict(title=h.chunk.title, section=h.chunk.section) for h in prepared.retrieval.hits],
                               used=[dict(title=e.chunk.title, section=e.chunk.section) for e in prepared.prompt.technical.entries])
                    print(json.dumps(doc, ensure_ascii=False), file=out, flush=True)
                    print(case["id"], doc["words"], doc["total_ms"], flush=True)
        finally:
            await client.aclose()

if __name__ == '__main__':
    asyncio.run(run())
