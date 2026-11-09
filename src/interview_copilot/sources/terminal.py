"""Stage-1 input: questions typed into the terminal."""

from __future__ import annotations

from .base import QuestionSource


class TerminalQuestionSource:
    """Reads one interview question per line from stdin."""

    prompt = "Question> "

    def __init__(self, prompt: str = prompt) -> None:
        self.prompt = prompt

    def get_question(self) -> str | None:
        """Next non-empty line, or ``None`` on EOF / Ctrl+C."""
        while True:
            try:
                line = input(self.prompt)
            except (EOFError, KeyboardInterrupt):
                return None
            question = line.strip()
            if question:
                return question
            # Blank line: just ask again.
