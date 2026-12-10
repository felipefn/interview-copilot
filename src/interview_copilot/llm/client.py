"""Streaming wrapper around the LM Studio API.

The rest of the app depends on this module (and on the small ``LLMError``
hierarchy below), never on the ``openai`` package directly, so the concrete
LLM provider can be swapped later without touching the REPL or the audio
pipeline.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import aclosing
from functools import cached_property
from typing import Any

import httpx2
import openai
from openai import OpenAI

from ..config import Settings
from . import prompts
from .streaming import ChatStream, StreamMetrics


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
        self._benchmark_instance: str | None = None

    @cached_property
    def _client(self) -> OpenAI:
        return OpenAI(**self._client_options())

    @cached_property
    def _http(self) -> httpx2.Client:
        return httpx2.Client(
            **self._http_options(), transport=httpx2.HTTPTransport(retries=self._settings.max_retries),
        )

    @cached_property
    def _async_http(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            **self._http_options(), transport=httpx2.AsyncHTTPTransport(retries=self._settings.max_retries),
        )

    def close(self) -> None:
        for name in ("_http", "_client"):
            if (client := self.__dict__.pop(name, None)) is not None:
                client.close()

    async def aclose(self) -> None:
        if (client := self.__dict__.pop("_async_http", None)) is not None:
            await client.aclose()

    @property
    def settings(self) -> Settings:
        return self._settings

    def stream_suggestion(self, question: str, metrics: StreamMetrics | None = None) -> Iterator[str]:
        """Yield the suggested answer for ``question`` as text chunks."""
        yield from self.stream_messages(prompts.build_messages(question), metrics)

    def stream_messages(
        self, messages: Sequence[prompts.Message], metrics: StreamMetrics | None = None,
    ) -> Iterator[str]:
        """Stream a system/user message pair through the configured backend."""
        metrics = metrics or StreamMetrics()
        openai_compatible = self._settings.backend == "openai"
        stream = ChatStream(metrics, openai_compatible=openai_compatible)
        try:
            request = self._request(messages)
            with self._http.stream("POST", self._chat_endpoint(), json=request) as response:
                metrics.mark("headers")
                if not response.is_success:
                    response.read()
                    self._check_response(response)
                for line in response.iter_lines():
                    if piece := stream.feed(line):
                        yield piece
                    if metrics.total is not None:
                        return
            ending = "[DONE]" if openai_compatible else "chat.end"
            raise LLMError(f"LM Studio closed the SSE stream before sending {ending}.")
        except (httpx2.HTTPError, ValueError, KeyError) as error:
            raise self._native_error(error) from error

    async def stream_context_suggestion(
        self, transcript: str, metrics: StreamMetrics | None = None,
    ) -> AsyncGenerator[str, None]:
        """Stream a suggestion without blocking capture and close the connection on cancellation."""
        async with aclosing(self.astream_messages(prompts.build_context_messages(transcript), metrics)) as stream:
            async for piece in stream:
                yield piece

    async def astream_messages(
        self, messages: Sequence[prompts.Message], metrics: StreamMetrics | None = None,
    ) -> AsyncGenerator[str, None]:
        """Stream prepared messages using either LM Studio backend."""
        metrics = metrics or StreamMetrics()
        openai_compatible = self._settings.backend == "openai"
        stream = ChatStream(metrics, openai_compatible=openai_compatible)
        try:
            request = self._request(messages)
            async with self._async_http.stream("POST", self._chat_endpoint(), json=request) as response:
                metrics.mark("headers")
                if not response.is_success:
                    await response.aread()
                    self._check_response(response)
                async for line in response.aiter_lines():
                    if piece := stream.feed(line):
                        yield piece
                    if metrics.total is not None:
                        return
            ending = "[DONE]" if openai_compatible else "chat.end"
            raise LLMError(f"LM Studio closed the SSE stream before sending {ending}.")
        except (httpx2.HTTPError, ValueError, KeyError) as error:
            raise self._native_error(error) from error

    def warm_model(self) -> str:
        """Use an existing loaded instance or load the configured model once before measuring."""
        model = self._settings.model
        try:
            response = self._http.get("models")
            self._check_response(response)
            for entry in response.json()["models"]:
                for instance in entry["loaded_instances"]:
                    if model in (entry["key"], instance["id"]):
                        self._benchmark_instance = instance["id"]
                        return instance["id"]

            response = self._http.post("models/load", json={"model": model})
            self._check_response(response)
            self._benchmark_instance = response.json()["instance_id"]
            return self._benchmark_instance
        except (httpx2.HTTPError, ValueError, KeyError) as error:
            raise self._native_error(error) from error

    def _http_options(self) -> dict[str, Any]:
        s = self._settings
        return {
            "base_url": f"{self._server_root()}/api/v1/",
            "headers": {"Authorization": f"Bearer {s.api_key}"},
            "timeout": self._client_options()["timeout"],
        }

    def _server_root(self) -> str:
        return self._settings.base_url.rstrip("/").removesuffix("/api/v1").removesuffix("/v1")

    def _chat_endpoint(self) -> str:
        if self._settings.backend == "openai":
            return f"{self._server_root()}/v1/chat/completions"
        return "chat"

    def _check_response(self, response: httpx2.Response) -> None:
        if response.is_success:
            return
        try:
            detail = response.json()["error"]
            if isinstance(detail, dict):
                detail = detail.get("message", "")
        except (ValueError, KeyError, TypeError):
            detail = ""
        detail_text = " ".join(str(detail).split()) if detail else ""
        message = f"LM Studio returned HTTP {response.status_code}"
        if detail_text:
            message += ": " + detail_text[:200]
        hint = ""
        if (
            response.status_code == 400
            and self._settings.backend == "native"
            and self._settings.disable_thinking
            and re.search(r"\breasoning\b", detail_text, re.IGNORECASE)
        ):
            hint = "If this model does not support reasoning=off, set IC_DISABLE_THINKING=0 to use its default."
        elif response.status_code == 401:
            hint = "Check IC_LMSTUDIO_API_KEY against the token configured in LM Studio."
        raise LLMHttpError(message, status_code=response.status_code, hint=hint)

    def _native_error(self, error: Exception) -> LLMError:
        url = self._settings.base_url
        if isinstance(error, httpx2.TimeoutException):
            return LLMTimeoutError(f"LM Studio at {url} took too long to respond.")
        if isinstance(error, httpx2.ConnectError):
            return LLMConnectionError(f"Could not connect to LM Studio at {url}.", hint="Start the local LM Studio server.")
        return LLMError(f"LM Studio stream failed: {error}")

    def _client_options(self) -> dict[str, Any]:
        s = self._settings
        return {
            "base_url": s.base_url,
            "api_key": s.api_key,
            "max_retries": s.max_retries,
            "timeout": httpx2.Timeout(
                connect=s.connect_timeout, read=s.read_timeout, write=s.connect_timeout, pool=s.connect_timeout,
            ),
        }

    def _request(self, messages: Sequence[prompts.Message]) -> dict[str, Any]:
        s = self._settings
        request: dict[str, Any] = {
            "model": self._benchmark_instance or s.model, "temperature": s.temperature, "stream": True,
        }
        if s.backend == "openai":
            request.update(messages=messages, max_tokens=s.max_tokens, stream_options={"include_usage": True})
            if s.disable_thinking:
                request["chat_template_kwargs"] = {"enable_thinking": False}
            return request
        request.update(
            system_prompt=messages[0]["content"], input=messages[1]["content"], max_output_tokens=s.max_tokens, store=False,
        )
        if s.disable_thinking:
            request["reasoning"] = "off"
        return request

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
