"""Command-line entry point for interview practice and knowledge preparation."""

from __future__ import annotations

import sys
from contextlib import closing
from typing import TYPE_CHECKING

from .config import Settings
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


def run(settings: Settings) -> int:
    """Run the REPL until the user quits; return a process exit code."""
    from .llm.client import LLMClient, LLMError
    from .llm.streaming import StreamMetrics
    from .rag.answer_output import AnswerOutput

    client = LLMClient(settings)
    source = TerminalQuestionSource()

    print(BANNER)
    print(f"Model: {settings.model}  @ {settings.base_url}")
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
        output = AnswerOutput(question)
        try:
            metrics = StreamMetrics()
            with closing(client.stream_suggestion(question, metrics)) as stream:
                for piece in stream:
                    if visible := output.feed(piece):
                        print(visible, end="", flush=True)
            tail, _ = output.finish()
            print(tail, end="", flush=True)
            print(f"\n[timing] {metrics.summary()}", flush=True)
        except LLMError as error:
            print()
            _print_error(error)
        except KeyboardInterrupt:
            print("\n(interrupted — try again)\n")
        finally:
            output.interrupt()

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
    raise SystemExit(run(Settings.from_env()))
