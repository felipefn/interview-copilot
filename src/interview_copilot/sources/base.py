"""Common interface for question sources.

Stage 1 ships :class:`~interview_copilot.sources.terminal.TerminalQuestionSource`
(typing questions). Stage 2 will add an *audio* source built from
:mod:`interview_copilot.audio` (microphone capture) and
:mod:`interview_copilot.transcription` (Whisper), and the REPL will not need
to change: it only depends on this protocol.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class QuestionSource(Protocol):
    """Yields interview questions (in English), one at a time."""

    def get_question(self) -> str | None:
        """Return the next question, or ``None`` to quit.

        Implementations should block until a full question is available and
        must never raise for normal control flow (EOF, Ctrl+C) — return
        ``None`` instead.
        """
        ...
