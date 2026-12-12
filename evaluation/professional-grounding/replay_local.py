"""Verify final partial-evidence handling and measure local overhead without an LLM."""

import asyncio
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from timeit import repeat

from interview_copilot.adaptive_question import AnswerStyle, understand_question
from interview_copilot.config import Settings
from interview_copilot.rag.inspection import GenerationInspection
from interview_copilot.rag.live_answer import LiveAnswerSession, stream_live_answer
from interview_copilot.rag.professional import load_candidate, retrieve_professional
from interview_copilot.rag.professional_grounding import profile_query
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


class NoModel:
    def astream_messages(self, *_):
        raise AssertionError("This case must be answered from the recorded facts")


async def main():
    cases = [json.loads(line) for line in (HERE / "dataset.jsonl").read_text().splitlines()]
    candidate = load_candidate(HERE / "candidate.toml")
    job = (HERE / "job-fictional.md").read_text()
    profiles = load_profiles(ROOT / "knowledge")
    settings = Settings("http://127.0.0.1:1234/v1", "fixture", "fixture-secret", 0, 384, 8, 120, 0, False)
    runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "fixture")
    summaries = {}
    local_results = {}
    for case in cases:
        key, question, profile = (case[field] for field in ("id", "question", "profile"))
        source = candidate if case.get("candidate", True) else None
        plan = understand_question(question, for_technical_retrieval=True)
        session = LiveAnswerSession(settings, profiles[profile], runtime, None, candidate=source, job_description=job)
        turn = (TranscriptionEvent("final", "one", question, 0),)
        prepared = session.prepare(turn)
        grounding = prepared.prompt.grounding
        assert grounding.mode == case["expected"]

        def previous():
            return retrieve_professional(source, question, profile, job) if source else None

        def policy():
            return profile_query(source, plan, profile, job)

        artifact = json.loads((HERE / "results" / f"{key}.json").read_text())
        model_text = artifact["output"]["processed_text"]

        def diagnostics():
            return grounding.alerts(model_text)

        def timing(action):
            return round(median(repeat(action, number=2000, repeat=5)) * 1000 / 2000, 4)

        summaries[key] = {"previous_query_ms": timing(previous), "new_query_ms": timing(policy),
                          "diagnostics_ms": timing(diagnostics), "final_alerts_on_original_output": diagnostics()}
        if grounding.structured_answer() is None:
            continue
        timings = []
        inspector = GenerationInspection("fixture", key, key, {}, profile, AnswerStyle.NATURAL.value, settings.api_key)
        triggered_at = perf_counter()
        prepared = session.prepare(turn, inspector=inspector)
        visible = "".join([piece async for piece in stream_live_answer(
            prepared, NoModel(), triggered_at, None, on_timing=timings.append, inspector=inspector,
        )])
        assert not inspector.raw
        assert inspector.professional_grounding["delivery"] == "confirmed_excerpt"
        local_results[key] = {"text": visible, "grounding": inspector.professional_grounding,
                              "first_visible_ms": timings[0].first_visible_ms,
                              "end_to_end_ms": timings[0].end_to_end_ms}
    (HERE / "local-replay.json").write_text(json.dumps({
        "synthetic_cases": summaries, "local_replays": local_results, "model_requests": 0,
    }, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
