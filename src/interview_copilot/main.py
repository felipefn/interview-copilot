"""Command-line entry point for interview practice and knowledge preparation."""

from __future__ import annotations

import argparse
import sys
from contextlib import closing
from time import perf_counter
from typing import TYPE_CHECKING

from .config import Settings
from .llm.cloud import CloudSharing, add_cloud_arguments
from .sources.terminal import TerminalQuestionSource

if TYPE_CHECKING:
    from .llm.client import LLMError

_COMMANDS = {"quit", "exit", "q"}

BANNER = """\
==============================================
  Interview Copilot — stage 1 (answers core)
  100% local: LM Studio + Qwen, no cloud
==============================================
"""

HELP = """\
Type an interview question in English and press Enter. A suggested answer in
professional English (C1) appears as it is generated.

Commands:
  help   show this help
  quit   exit  (Ctrl+C / Ctrl+D work too)
"""


def _print_error(error: LLMError) -> None:
    print(f"\n[error] {error.message}")
    if error.hint:
        print(f"[hint]  {error.hint}")


def run(settings: Settings, sharing: CloudSharing = CloudSharing()) -> int:
    """Run the REPL until the user quits; return a process exit code."""
    from .llm.client import LLMClient, LLMError
    from .llm.cloud import cloud_provider
    from .llm.prompts import build_messages
    from .llm.streaming import StreamMetrics
    from .rag.answer_output import AnswerOutput

    cloud = settings.uses_cloud
    if cloud:
        try:
            sharing.require_question()
        except LLMError as error:
            _print_error(error)
            return 1
    client = cloud_provider(settings, sharing) if cloud else LLMClient(settings)
    source = TerminalQuestionSource()

    print(f"Interview Copilot — {settings.generation_provider} practice session" if cloud else BANNER)
    print(f"Model: {settings.model}  | Provider: {settings.generation_provider}")
    if cloud:
        availability = client.availability()
        if availability.error is not None:
            _print_error(availability.error)
            client.close()
            return 1
        ok, detail = True, availability.detail
    else:
        ok, detail = client.check_model()
    print(f"Status: {detail}")
    if not ok:
        print(
            "You can keep asking, but no answers will be generated until the "
            "server is up and the model is loaded."
        )
    print(HELP)

    while True:
        question = source.get_question()
        if question is None:  # EOF / Ctrl+C
            break
        command = question.lower()
        if command in _COMMANDS:
            break
        if command == "help":
            print(HELP)
            continue

        print("Suggestion: ", end="", flush=True)
        if cloud:
            from .adaptive_question import understand_question

            question = understand_question(question).question
        output = AnswerOutput(question, spoken=True)
        metrics = StreamMetrics()
        first_visible = None
        try:
            pieces = (client.stream_messages(build_messages(question), metrics) if cloud
                      else client.stream_suggestion(question, metrics))
            with closing(pieces) as stream:
                for piece in stream:
                    if visible := output.feed(piece):
                        if first_visible is None and visible.strip():
                            first_visible = perf_counter() - metrics.started_at
                        print(visible, end="", flush=True)
            tail, _ = output.finish()
            if first_visible is None and tail.strip():
                first_visible = perf_counter() - metrics.started_at
            print(tail, end="", flush=True)
            if not cloud:
                print(f"\n[timing] {metrics.summary()}", flush=True)
        except LLMError as error:
            print()
            _print_error(error)
        except KeyboardInterrupt:
            print("\n(interrupted — try again)\n")
        finally:
            output.interrupt()
            if metrics.cloud is not None:
                from .llm.metrics import seconds

                print(f"\n[OpenAI] {metrics.cloud.summary()}  first visible={seconds(first_visible)}"
                      f"  total={seconds(metrics.total)}", flush=True)

    print("Good luck with your interviews!")
    client.close()
    return 0


def main() -> None:
    """Console-script entry point (``uv run interview-copilot``)."""
    if sys.argv[1:2] == ["rag"]:
        from .rag.cli import run_rag

        raise SystemExit(run_rag(sys.argv[2:]))
    if sys.argv[1:2] == ["understand"]:
        from .question_understanding import run_understand

        raise SystemExit(run_understand(sys.argv[2:]))
    if sys.argv[1:2] == ["transcribe-system"]:
        from .transcription.cli import run_transcription

        raise SystemExit(run_transcription(sys.argv[2:]))
    if sys.argv[1:2] == ["live"]:
        from .live import run_live

        raise SystemExit(run_live(sys.argv[2:]))
    if sys.argv[1:2] == ["check-backend"]:
        from .diagnostics import run_diagnostics

        raise SystemExit(run_diagnostics(sys.argv[2:]))
    if sys.argv[1:2] == ["profile-editor-read"]:
        from .profile_editor import run_profile_editor_read

        raise SystemExit(run_profile_editor_read(sys.argv[2:]))
    if sys.argv[1:2] == ["benchmark"]:
        from .llm.benchmark import run_benchmark

        raise SystemExit(run_benchmark(sys.argv[2:]))
    settings = Settings.from_env()
    if settings.uses_cloud:
        parser = argparse.ArgumentParser(prog="interview-copilot")
        add_cloud_arguments(parser)
        raise SystemExit(run(settings, CloudSharing.from_args(parser.parse_args())))
    raise SystemExit(run(settings))
