"""Run five timed suggestions using a single loaded LM Studio model instance."""

from __future__ import annotations

import argparse
import sys
from statistics import median

from ..config import Settings
from .client import LLMClient, LLMError
from .streaming import TIMING_FIELDS, StreamMetrics, seconds

QUESTIONS = (
    "How do you organize your work when you have several deadlines?",
    "How do you handle feedback from a teammate?",
    "What do you do when you need to learn a new tool quickly?",
    "How would you explain a technical problem to a customer?",
    "How do you help a team make a decision when people disagree?",
)


def run_benchmark(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot benchmark", description=__doc__)
    parser.parse_args(args)
    settings = Settings.from_env()
    client = LLMClient(settings)
    reasoning = "off" if settings.disable_thinking else "server default"
    print(f"model={settings.model}  temperature={settings.temperature}  max_tokens={settings.max_tokens}  reasoning={reasoning}", flush=True)
    runs = []
    try:
        print("Preparing the LM Studio model outside the timed runs…", flush=True)
        instance = client.warm_model()
        print(f"Using loaded model instance {instance}.", flush=True)
        for index, question in enumerate(QUESTIONS, 1):
            print(f"\n[{index}/{len(QUESTIONS)}] {question}", flush=True)
            metrics = StreamMetrics()
            for text in client.stream_suggestion(question, metrics):
                print(text, end="", flush=True)
            print(f"\n[timing] {metrics.summary()}", flush=True)
            if metrics.model_load is not None or (metrics.model_instance and metrics.model_instance != instance):
                print(f"[benchmark] Model residency changed during this run (load={seconds(metrics.model_load)}).", flush=True)
            runs.append(metrics)
    except LLMError as error:
        print(f"[error] {error.message}", file=sys.stderr)
        if error.hint:
            print(f"[hint] {error.hint}", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    finally:
        client.close()

    if runs:
        columns = []
        for name in TIMING_FIELDS:
            values = [value for run in runs if (value := getattr(run, name)) is not None]
            middle = median(values) if values else None
            columns.append(f"{name}={seconds(middle)} ({len(values)}/{len(runs)})")
        print("\n[median] " + "  ".join(columns), flush=True)
    return 0 if len(runs) == len(QUESTIONS) and all(run.visible is not None for run in runs) else 1
