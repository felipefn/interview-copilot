"""Streaming wrapper around the LM Studio API.

The rest of the app depends on this module (and on the small ``LLMError``
hierarchy below), never on the ``openai`` package directly, so the concrete
LLM provider can be swapped later without touching the REPL or the audio
pipeline.
"""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import aclosing
from functools import cached_property
from time import perf_counter
from typing import Any

import httpx2
import openai
from openai import OpenAI

from ..config import Settings
from . import prompts
from .streaming import ChatStream, StreamMetrics, StreamServerError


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
    """The connection or response exceeded the configured timeout."""

    def __init__(self, message: str, *, phase: str = "response", hint: str = "") -> None:
        super().__init__(message, hint=hint)
        self.phase = phase


class LLMStreamInterruptedError(LLMError):
    """The server disconnected before completing the suggestion."""


class LLMResponseError(LLMError):
    """The server returned a response that does not match the API."""


class LLMOutputFormatError(LLMError):
    """The generated answer could not be published in a usable format."""


class LLMModelUnavailableError(LLMError):
    """LM Studio identified the selected model as unavailable."""


class LLMServerError(LLMError):
    """LM Studio sent an error inside a response stream."""


class LLMHttpError(LLMError):
    """The server answered with an HTTP error status code."""

    def __init__(self, message: str, *, status_code: int, hint: str = "") -> None:
        super().__init__(message, hint=hint)
        self.status_code = status_code


def describe_failure(error: Exception) -> tuple[str, str, str]:
    """Return a protocol code, user message and safe diagnostic, without upstream text."""
    if isinstance(error, LLMTimeoutError):
        if error.phase == "connection":
            return "lm_connection_timeout", "Connecting to LM Studio timed out. Check the local server and try again.", "phase=connect"
        return "lm_response_timeout", "LM Studio took too long to respond. You can try again when it is ready.", "phase=response"
    if isinstance(error, LLMConnectionError):
        return "lm_server_unavailable", "Could not reach LM Studio. Start its local server and request another suggestion.", "phase=connect"
    if isinstance(error, LLMModelUnavailableError):
        return "lm_model_unavailable", "The selected model is unavailable. Load it in LM Studio and request another suggestion.", "model_unavailable"
    if isinstance(error, LLMStreamInterruptedError):
        return "lm_stream_interrupted", "LM Studio disconnected before the answer finished. Check the server and request another suggestion.", "phase=stream"
    if isinstance(error, LLMOutputFormatError):
        return "answer_invalid_format", error.message, "invalid_answer_format"
    if isinstance(error, LLMResponseError):
        return "lm_invalid_response", "LM Studio returned an invalid response. Check the selected API and try again.", "invalid_response"
    if isinstance(error, LLMHttpError):
        status = error.status_code
        if status in (401, 403):
            return "lm_authentication_failed", "LM Studio denied access. Check the local API token.", f"http_status={status}"
        if status == 429:
            return "lm_server_busy", "LM Studio is busy. Wait a moment and request another suggestion.", "http_status=429"
        if status == 404:
            return "lm_http_error", "The LM Studio API endpoint was not found. Check the URL and API selection.", "http_status=404"
        return "lm_http_error", f"LM Studio returned HTTP {status}. Check the local server and try again.", f"http_status={status}"
    if isinstance(error, LLMServerError):
        return "lm_server_error", "LM Studio reported a generation error. Check its local server and try again.", "phase=stream"
    return "answer_failed", "The backend could not generate a suggestion.", "unclassified"


def _model_unavailable(detail: object) -> bool:
    if isinstance(detail, dict):
        if detail.get("code") in ("model_not_found", "model_not_loaded", "model_unavailable"):
            return True
        detail = detail.get("message")
    if not isinstance(detail, str):
        return False
    return re.match(
        r"^(?:no (?:llm )?models?(?: are| is)? loaded\b|(?:the )?(?:requested |selected )?model\b"
        r"[^\n]{0,160}\b(?:not (?:found|loaded|available)|does not exist)\b|failed to find (?:a )?model\b)",
        detail.strip(), flags=re.IGNORECASE,
    ) is not None


def _translate_error(exc: Exception) -> LLMError:
    """Map ``openai`` SDK exceptions onto our friendly, printable hierarchy."""
    if isinstance(exc, openai.APITimeoutError):
        return LLMTimeoutError(
            "LM Studio took too long to respond.",
            hint=(
                "The model may still be loading, or the machine is busy. "
                "Wait a few seconds and try again."
            ),
        )
    if isinstance(exc, openai.APIConnectionError):
        return LLMConnectionError(
            "Could not connect to LM Studio.",
            hint="Start the local LM Studio server and check the selected model.",
        )
    if isinstance(exc, openai.AuthenticationError):
        return LLMHttpError(
            "LM Studio rejected the request (HTTP 401).",
            status_code=401,
            hint="Check the configured LM Studio API token.",
        )
    if isinstance(exc, openai.RateLimitError):
        return LLMHttpError(
            "LM Studio is busy (HTTP 429).",
            status_code=429,
            hint="Wait a few seconds and try again.",
        )
    if isinstance(exc, openai.APIStatusError):
        return LLMHttpError(
            f"LM Studio returned HTTP {exc.status_code}.",
            status_code=exc.status_code,
            hint=(
                "If the model id is wrong, check the 'id' shown in LM Studio "
                "and set IC_LMSTUDIO_MODEL to a loaded model."
            ),
        )
    return LLMResponseError("LM Studio returned an invalid response.")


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
            request, endpoint = self._prepared_request(messages, metrics)
            with self._http.stream("POST", endpoint, json=request) as response:
                metrics.mark("headers")
                if not response.is_success:
                    response.read()
                    self._check_response(response)
                self._check_stream_content(response)
                for line in response.iter_lines():
                    if piece := stream.feed(line):
                        yield piece
                    if metrics.total is not None:
                        return
            ending = "[DONE]" if openai_compatible else "chat.end"
            raise LLMStreamInterruptedError(f"LM Studio closed the SSE stream before sending {ending}.")
        except (httpx2.HTTPError, StreamServerError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            raise self._native_error(error, with_headers=metrics.headers is not None) from error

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
            request, endpoint = self._prepared_request(messages, metrics)
            async with self._async_http.stream("POST", endpoint, json=request) as response:
                metrics.mark("headers")
                if not response.is_success:
                    await response.aread()
                    self._check_response(response)
                self._check_stream_content(response)
                async for line in response.aiter_lines():
                    if piece := stream.feed(line):
                        yield piece
                    if metrics.total is not None:
                        return
            ending = "[DONE]" if openai_compatible else "chat.end"
            raise LLMStreamInterruptedError(f"LM Studio closed the SSE stream before sending {ending}.")
        except (httpx2.HTTPError, StreamServerError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            raise self._native_error(error, with_headers=metrics.headers is not None) from error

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
        except (ValueError, KeyError, TypeError):
            detail = ""
        if response.status_code in (400, 404, 409, 422, 503) and _model_unavailable(detail):
            raise LLMModelUnavailableError("The selected model is unavailable in LM Studio.")
        if isinstance(detail, dict):
            detail = detail.get("message", "")
        detail_text = " ".join(str(detail).split()) if detail else ""
        message = f"LM Studio returned HTTP {response.status_code}"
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

    @staticmethod
    def _check_stream_content(response: httpx2.Response) -> None:
        media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type in ("application/json", "text/html") or media_type.endswith("+json"):
            raise LLMResponseError("LM Studio returned a non-streaming response to a streaming request.")

    def _native_error(self, error: Exception, *, with_headers: bool = False) -> LLMError:
        if isinstance(error, httpx2.ConnectTimeout):
            return LLMTimeoutError("Connecting to LM Studio timed out.", phase="connection")
        if isinstance(error, httpx2.TimeoutException):
            return LLMTimeoutError("LM Studio took too long to respond.")
        if isinstance(error, httpx2.ConnectError):
            return LLMConnectionError("Could not connect to LM Studio.", hint="Start the local LM Studio server.")
        if isinstance(error, StreamServerError):
            if _model_unavailable(error.detail):
                return LLMModelUnavailableError("The selected model is unavailable in LM Studio.")
            return LLMServerError("LM Studio reported a generation error.")
        if with_headers and isinstance(error, (httpx2.ReadError, httpx2.RemoteProtocolError)):
            return LLMStreamInterruptedError("LM Studio disconnected during the answer.")
        return LLMResponseError("LM Studio returned an invalid response.")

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

    def _prepared_request(self, messages: Sequence[prompts.Message], metrics: StreamMetrics) -> tuple[dict, str]:
        started = perf_counter() if metrics.inspector is not None else None
        request, endpoint = self._request(messages), self._chat_endpoint()
        if metrics.inspector is not None and started is not None:
            metrics.request_preparation_ms = (perf_counter() - started) * 1000
            effective_endpoint = endpoint if self._settings.backend == "openai" else f"{self._server_root()}/api/v1/{endpoint}"
            metrics.inspector.record_request(request, effective_endpoint, self._settings.backend)
        return request, endpoint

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
            error = _translate_error(exc)
            return False, f"{error.message} {error.hint}".strip()
        for model in models.data:
            if model.id == s.model:
                return True, f"model '{model.id}' is loaded and ready"
        available = ", ".join(m.id for m in models.data[:5]) or "none"
        return False, f"server is up, but '{s.model}' is not loaded (available: {available})"
