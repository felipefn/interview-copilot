"""Replay the three selection conditions without running answer generation."""

import argparse
import json
import sys
from pathlib import Path
from statistics import median
from unittest.mock import patch

LEGACY = Path(__file__).resolve().parents[1] / "adaptive-rag-v2"
sys.path.insert(0, str(LEGACY))

from evaluate_selection import (
    DEFAULT_TOP_K,
    DEFAULT_VOCABULARY,
    KNOWLEDGE,
    EstimatedTokenCounter,
    LiveAnswerSession,
    Settings,
    TechnicalVocabulary,
    TokenRuntime,
    compatible_cases,
    ingest_technical_knowledge,
    load_profiles,
    open_retrieval_session,
    sample,
)
from interview_copilot.rag import adaptive_selection

VARIANTS = ("v1", "v2", "v2_fixed")


def disabled_rescue(*_):
    return None


def measure(session, case, strategy, condition):
    if condition == "v2":
        # The new rescue is the only production change. Remove it locally to
        # reconstruct V2 while using the same candidates and Context Builder.
        with patch.object(adaptive_selection, "_sparse_compound_support", disabled_rescue):
            return sample(session, case, strategy, 2)
    return sample(session, case, strategy, 1 if condition == "v1" else 2)


def replay(strategy, repetitions):
    runtime = TokenRuntime(EstimatedTokenCounter(), 8192, "qwen3.5-9b-mlx")
    config = Settings("http://127.0.0.1:1234/v1", runtime.model_id, "lm-studio", 0, 384, 5, 120, 0, False)
    cases = compatible_cases()
    records = []
    profiles = load_profiles(KNOWLEDGE)
    for profile, spec in profiles.items():
        if strategy == "hybrid" and profile != "hybrid":
            continue
        corpus = ingest_technical_knowledge(KNOWLEDGE, profile=profile)
        vocabulary = TechnicalVocabulary.load(DEFAULT_VOCABULARY, spec)
        with open_retrieval_session(corpus, profile=profile, strategy=strategy, settings=config) as retrieval:
            if retrieval.strategy != strategy:
                raise RuntimeError(f"Expected {strategy}, got {retrieval.strategy}")
            session = LiveAnswerSession(config, spec, runtime,
                                        lambda query: retrieval.search(query, top_k=DEFAULT_TOP_K),
                                        vocabulary=vocabulary)
            for case in (case for case in cases if case["profile"] == profile):
                samples = {variant: [] for variant in VARIANTS}
                for variant in VARIANTS:
                    measure(session, case, strategy, variant)
                for trial in range(repetitions):
                    rotation = trial % len(VARIANTS)
                    for variant in VARIANTS[rotation:] + VARIANTS[:rotation]:
                        samples[variant].append(measure(session, case, strategy, variant))
                record = {"case": case}
                for variant, measurements in samples.items():
                    result = measurements[0]
                    if any(item["strategy"] not in {strategy, "skipped"} for item in measurements):
                        raise RuntimeError(f"Query fell back for {case['id']}")
                    if any(item["selected"] != result["selected"] or item["tokens"] != result["tokens"]
                           for item in measurements):
                        raise RuntimeError(f"Selection was unstable for {case['id']}, {variant}")
                    result["latency_ms"] = {
                        key: round(median(item["latency_ms"][key] for item in measurements), 4)
                        for key in result["latency_ms"]
                    }
                    result["candidates"] = [
                        {key: value for key, value in item.items() if key != "included_text"}
                        for item in result["candidates"]
                    ]
                    record[variant] = result
                records.append(record)
    return {"strategy": strategy, "repetitions": repetitions,
            "token_method": runtime.counter.method, "cases": records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--strategy", choices=("bm25", "hybrid"), default="bm25")
    parser.add_argument("--repetitions", type=int, default=9)
    args = parser.parse_args()
    args.output.write_text(json.dumps(replay(args.strategy, args.repetitions), ensure_ascii=False, indent=2) + "\n")
