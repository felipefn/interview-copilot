"""Replay both live evidence policies against the historical development questions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median

from interview_copilot.config import Settings
from interview_copilot.question_understanding import DEFAULT_VOCABULARY, TechnicalVocabulary
from interview_copilot.rag.inspection import GenerationInspection
from interview_copilot.rag.live_answer import LIVE_TECHNICAL_BUDGET, LiveAnswerSession
from interview_copilot.rag.profiles import load_profiles
from interview_copilot.rag.retrieval import DEFAULT_TOP_K
from interview_copilot.rag.search import ingest_technical_knowledge, open_retrieval_session
from interview_copilot.rag.token_count import EstimatedTokenCounter, TokenRuntime
from interview_copilot.transcription.source import TranscriptionEvent

HERE = Path(__file__).resolve().parent
EVALUATION = HERE.parent
KNOWLEDGE = EVALUATION.parent / "knowledge"


def compatible_cases() -> list[dict]:
    golden = EVALUATION / "retrieval_golden.jsonl"
    regression = EVALUATION / "technical-regression/dataset.jsonl"
    rows = [json.loads(line) for line in golden.read_text().splitlines()]
    regression_rows = [json.loads(line) for line in regression.read_text().splitlines()]
    return [row for row in rows if row["split"] == "dev"] + [
        row for row in regression_rows
        if row["split"] in {"known", "development"} and row["id"] != "tr-json-format"
    ]


def sample(session, case, strategy, version):
    inspector = GenerationInspection("fixture", case["id"], "fixture", {},
                                     case["profile"], "natural", None, requested_strategy=strategy)
    turn = (TranscriptionEvent("final", "fixture", case["question"], 0),)
    result = session.prepare(turn, inspector=inspector, policy_version=version)
    entries = result.prompt.technical.entries if result.prompt.technical else ()
    selected = [{"id": entry.chunk.id, "path": entry.chunk.path, "section": entry.chunk.section,
                 "partial": entry.partial} for entry in entries]
    details = inspector.retrieval
    assert details["technical_context_tokens"] <= LIVE_TECHNICAL_BUDGET
    return {
        "strategy": details["strategy"], "reason": details.get("decision"),
        "selected": selected, "candidates": details["chunks"],
        "tokens": details["technical_context_tokens"], "intent_coverage": details.get("intent_coverage"),
        "latency_ms": {key: inspector.latencies[key] or 0
                       for key in ("technical_search", "adaptive_selection", "context_builder")},
    }


def run(output: Path, hybrid: bool, repetitions: int):
    profiles = load_profiles(KNOWLEDGE)
    cases = compatible_cases()
    runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "qwen3.5-9b-mlx")
    config = Settings("http://127.0.0.1:1234/v1", runtime.model_id, "lm-studio",
                      0, 384, 5, 120, 0, False)
    results = []
    for profile, spec in profiles.items():
        if hybrid and profile != "hybrid":
            continue
        strategy = "hybrid" if hybrid else "bm25"
        corpus = ingest_technical_knowledge(KNOWLEDGE, profile=profile)
        vocabulary = TechnicalVocabulary.load(DEFAULT_VOCABULARY, spec)
        with open_retrieval_session(corpus, profile=profile, strategy=strategy, settings=config) as retrieval:
            if retrieval.strategy != strategy:
                raise RuntimeError(f"Expected {strategy}, got {retrieval.strategy}")
            session = LiveAnswerSession(config, spec, runtime,
                                        lambda query: retrieval.search(query, top_k=DEFAULT_TOP_K),
                                        vocabulary=vocabulary)
            for case in (case for case in cases if case["profile"] == profile):
                record = {"case": case}
                for version in (1, 2):
                    sample(session, case, strategy, version)  # warm per-query path before timing
                samples = {1: [], 2: []}
                for trial in range(repetitions):
                    for version in ((1, 2) if trial % 2 == 0 else (2, 1)):
                        samples[version].append(sample(session, case, strategy, version))
                for version, measured in samples.items():
                    result = measured[0]
                    result["latency_ms"] = {
                        key: round(median(item["latency_ms"][key] for item in measured), 4)
                        for key in result["latency_ms"]
                    }
                    if result["strategy"] not in {strategy, "skipped"}:
                        raise RuntimeError(f"Query fell back for {case['id']}")
                    record[f"v{version}"] = result
                results.append(record)
    output.write_text(json.dumps({"strategy": "hybrid" if hybrid else "bm25", "repetitions": repetitions,
                                  "token_method": runtime.counter.method, "cases": results},
                                 ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--hybrid", action="store_true")
    parser.add_argument("--repetitions", type=int, default=7)
    args = parser.parse_args()
    run(args.output, args.hybrid, args.repetitions)
