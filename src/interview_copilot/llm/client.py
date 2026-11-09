"""Thin, error-tolerant wrapper around the LM Studio OpenAI-compatible API.

The rest of the app depends on this module (and on the small ``LLMError``
hierarchy below), never on the ``openai`` package directly, so the concrete
LLM provider can be swapped later without touching the REPL or the audio
pipeline.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx2
import openai
from openai import OpenAI

from ..config import Settings
from . import prompts


class LLMError(RuntimeError):
    """Base class for user-facing LLM failures.

    ``message`` is a one-line, safe-to-print explanation; ``hint`` is an
    optional actionable suggestion (e.g. "start LM Studio").
    """

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class LLMConnectionError(LLMError):
    """Could not reach the LM Studio server at all."""


class LLMTimeoutError(LLMError):
    """The server did not answer within the configured timeout."""


class LLMHttpError(LLMError):
    """The server answered with an HTTP error status code."""

    def __init__(self, message: str, *, status_code: int, hint: str = "") -> None:
        super().__init__(message, hint=hint)
        self.status_code = status_code


def _error_body_preview(exc: openai.APIStatusError) -> str:
    body = exc.body
    if isinstance(body, str):
        text = body
    elif body is None:
        text = ""
    else:
        try:
            text = json.dumps(body)
        except (TypeError, ValueError):
            text = str(body)
    return " ".join(text.split())[:200]


def _translate_error(exc: Exception, settings: Settings) -> LLMError:
    """Map ``openai`` SDK exceptions onto our friendly, printable hierarchy."""
    if isinstance(exc, openai.APITimeoutError):
        return LLMTimeoutError(
            f"LM Studio at {settings.base_url} took too long to respond.",
            hint=(
                "The model may still be loading, or the machine is busy. "
                "Wait a few seconds and try again."
            ),
        )
    if isinstance(exc, openai.APIConnectionError):
        return LLMConnectionError(
            f"Could not connect to LM Studio at {settings.base_url}.",
            hint=(
                "Start LM Studio and enable the local server "
                f"(Settings > Server), then load the model '{settings.model}'."
            ),
        )
    if isinstance(exc, openai.AuthenticationError):
        return LLMHttpError(
            "LM Studio rejected the request (HTTP 401).",
            status_code=401,
            hint=(
                "A local LM Studio setup should not need a real API key. "
                "Check IC_LMSTUDIO_BASE_URL points at your LM Studio server."
            ),
        )
    if isinstance(exc, openai.RateLimitError):
        return LLMHttpError(
            "LM Studio is busy (HTTP 429).",
            status_code=429,
            hint="Wait a few seconds and try again.",
        )
    if isinstance(exc, openai.APIStatusError):
        preview = _error_body_preview(exc)
        return LLMHttpError(
            f"LM Studio returned HTTP {exc.status_code}"
            + (f": {preview}" if preview else "."),
            status_code=exc.status_code,
            hint=(
                "If the model id is wrong, check the 'id' shown in LM Studio "
                "and set IC_LMSTUDIO_MODEL to a loaded model."
            ),
        )
    return LLMError(f"Unexpected error while talking to LM Studio: {exc!r}")


class LLMClient:
    """Streams answer suggestions from a local LLM server."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = OpenAI(
            base_url=settings.base_url,
            api_key=settings.api_key,
            max_retries=settings.max_retries,
            timeout=httpx2.Timeout(
                connect=settings.connect_timeout,
                read=settings.read_timeout,  # max idle time *between* tokens
                write=settings.connect_timeout,
                pool=settings.connect_timeout,
            ),
        )

    @property
    def settings(self) -> Settings:
        return self._settings

    def stream_suggestion(self, question: str) -> Iterator[str]:
        """Yield the suggested answer for ``question`` as text chunks.

        Raises an :class:`LLMError` subclass (connection, timeout or HTTP
        error) with a user-friendly message; these are safe to print as-is.
        """
        s = self._settings
        request: dict[str, Any] = {
            "model": s.model,
            "messages": prompts.build_messages(question),
            "temperature": s.temperature,
            "max_tokens": s.max_tokens,
            "stream": True,
        }
        if s.disable_thinking:
            # LM Studio exposes this to Qwen3 chat templates; it keeps the
            # model's internal "thinking" short instead of letting it eat
            # the whole token budget before the visible answer starts.
            request["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        try:
            stream = self._client.chat.completions.create(**request)
            for chunk in stream:
                if not chunk.choices:
                    continue
                piece = chunk.choices[0].delta.content
                if piece:
                    yield piece
        except Exception as exc:  # translate any SDK/transport failure
            raise _translate_error(exc, s) from exc

    def check_model(self) -> tuple[bool, str]:
        """Cheap startup probe: is the configured model actually loaded?

        Returns ``(ok, detail)`` where ``detail`` is a short status line.
        """
        s = self._settings
        try:
            models = self._client.models.list()
        except Exception as exc:
            error = _translate_error(exc, s)
            return False, f"{error.message} {error.hint}".strip()
        for model in models.data:
            if model.id == s.model:
                return True, f"model '{model.id}' is loaded and ready"
        available = ", ".join(m.id for m in models.data[:5]) or "none"
        return False, f"server is up, but '{s.model}' is not loaded (available: {available})"
