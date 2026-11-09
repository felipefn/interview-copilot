"""Command-line entry point: a REPL that turns questions into suggestions.

Stage 1 pipeline:  terminal  →  LLM client (streaming)  →  terminal.
Stage 2 will replace/augment the terminal source with
microphone → Whisper, reusing the same ``QuestionSource`` protocol.
"""

from __future__ import annotations

import sys

from .config import Settings
from .llm.client import LLMClient, LLMError
from .sources.terminal import TerminalQuestionSource

_COMMANDS = {"quit", "exit", "q"}

BANNER = """\
==============================================
  Interview Copilot — stage 1 (answers core)
  100% local: LM Studio + Qwen, no cloud
==============================================
"""

HELP = """\
Type an interview question in English and press Enter; a suggested answer
(A2-B1, 2-4 sentences) is typed out as it is generated.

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
        try:
            for piece in client.stream_suggestion(question):
                print(piece, end="", flush=True)
            print()
        except LLMError as error:
            print()
            _print_error(error)
        except KeyboardInterrupt:
            print("\n(interrupted — try again)\n")

    print("Good luck with your interviews!")
    return 0


def main() -> None:
    """Console-script entry point (``uv run interview-copilot``)."""
    raise SystemExit(run(Settings.from_env()))
