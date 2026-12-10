"""Accelerated detector/context replay. No audio, subprocess, or inference."""
import argparse
from collections import Counter
import json
from pathlib import Path
import time

from interview_copilot.conversation import ConversationContextManager
from interview_copilot.question_detection import QuestionDetector
from interview_copilot.transcription.source import TranscriptionEvent

FIXTURE = Path(__file__).with_name("questions.tsv")


def run():
    simulated_time = 0.0
    context = ConversationContextManager(clock=lambda: simulated_time)
    detector = QuestionDetector()
    trace = []
    counts = Counter()
    real_start = time.perf_counter()
    for slot, line in enumerate(FIXTURE.read_text().splitlines()):
        category, text = line.split("\t", 1)
        simulated_time = 60.0 * slot
        clips = [text]
        if category == "active":
            clips.append("And how would you test it?")
        if category == "followup":
            clips.append("What about the main trade-off?")
        for clip, text in enumerate(clips):
            simulated_time += 3.0
            identifier = f"{slot}.{clip}"
            stamp = round(simulated_time * 1000)
            first = TranscriptionEvent("partial", identifier, " ".join(text.split()[:3]), stamp)
            final = TranscriptionEvent("final", identifier, text, stamp)
            decisions = []
            for item in (first, final, final):
                if context.apply(item):
                    decisions.extend(detector.observe(item, simulated_time))
                simulated_time += .1
            if (decision := detector.on_silence(simulated_time + 1.0)) is not None:
                decisions.append(decision)
            detected = [decision.question for decision in decisions if decision.question is not None]
            counts["expected_questions"] += category != "statement"
            counts["detected"] += len(detected)
            counts["duplicates"] += max(0, len(detected) - 1)
            counts["misses"] += category != "statement" and not detected
            counts["false_positives"] += category == "statement" and bool(detected)
            trace.append({"slot": slot, "clip": clip, "category": category, "detected": len(detected),
                          "recent_segments": len(context.snapshot()), "reasons": [d.reason for d in decisions]})
    return {"mode": "synthetic_revisions_no_audio_no_llm", "simulated_window_s": 3600,
            "elapsed_s": time.perf_counter() - real_start, "counts": dict(counts), "trace": trace}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    target = parser.parse_args().output
    target.write_text(json.dumps(run(), indent=2) + "\n")
