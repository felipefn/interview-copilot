"""LM Studio provider for its native and OpenAI-compatible local APIs."""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator, Generator, Iterator, Sequence
from contextlib import aclosing
from functools import cached_property
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit

import httpx2
import openai
from openai import OpenAI

from ..config import LOOPBACK_HOSTS, Settings
from . import prompts
from .errors import (
    LLMConnectionError,
    LLMError,
    LLMHttpError,
    LLMModelUnavailableError,
    LLMOutputFormatError,
    LLMResponseError,
    LLMServerError,
    LLMStreamInterruptedError,
    LLMTimeoutError,
)
from .metrics import StreamMetrics
from .provider import (
    AvailabilityStatus,
    ContentDelta,
    ExecutionLocation,
    GenerationCompleted,
    GenerationEvent,
    GenerationOptions,
    GenerationRequest,
    ModelAvailability,
    ModelIdentity,
    ProviderCapabilities,
    ReasoningMode,
    astream_text,
    stream_text,
)
from .streaming import ChatStream, StreamServerError


def describe_failure(error: Exception) -> tuple[str, str, str]:
    """Return a protocol code, user message and safe diagnostic, without upstream text."""
    from .cloud import CloudPermissionError
    from .openai_provider import OpenAIError

    if isinstance(error, OpenAIError):
        return error.code, error.message, "provider=openai"
    if isinstance(error, CloudPermissionError):
        return "openai_consent_required", error.message, "provider=openai"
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
                "and set IC_GENERATION_MODEL to a loaded model."
            ),
        )
    return LLMResponseError("LM Studio returned an invalid response.")


class LMStudioProvider:
    """Streams visible answer text from one configured LM Studio model."""

    def __init__(self, settings: Settings, *, context_window: int | None = None) -> None:
        if settings.uses_openai:
            raise LLMError("This operation requires LM Studio.")
        self._settings = settings
        self._context_window = context_window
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

    @property
    def model(self) -> ModelIdentity:
        return ModelIdentity(self._settings.generation_provider, self._benchmark_instance or self._settings.model)

    @property
    def options(self) -> GenerationOptions:
        s = self._settings
        reasoning = ReasoningMode.OFF if s.disable_thinking else ReasoningMode.DEFAULT
        return GenerationOptions(s.temperature, s.max_tokens, reasoning)

    @property
    def capabilities(self) -> ProviderCapabilities:
        endpoint = urlsplit(self._settings.generation_base_url)
        local = endpoint.hostname in LOOPBACK_HOSTS
        return ProviderCapabilities(
            execution=ExecutionLocation.LOCAL if local else ExecutionLocation.REMOTE,
            streaming=True,
            cancellation=True,
            context_window=self._context_window,
            explicit_reasoning_control=True,
            tokenizer=local and endpoint.scheme == "http",
            token_usage=True,
            inference_metrics=self._settings.backend == "native",
        )

    def stream_suggestion(self, question: str, metrics: StreamMetrics | None = None) -> Iterator[str]:
        """Yield the suggested answer for ``question`` as text chunks."""
        yield from self.stream_messages(prompts.build_messages(question), metrics)

    def stream_messages(
        self, messages: Sequence[prompts.Message], metrics: StreamMetrics | None = None,
    ) -> Generator[str, None, None]:
        yield from stream_text(self, messages, metrics)

    def generate(
        self, request: GenerationRequest, metrics: StreamMetrics | None = None,
    ) -> Generator[GenerationEvent, None, None]:
        metrics = metrics or StreamMetrics()
        openai_compatible = self._settings.backend == "openai"
        stream = ChatStream(metrics, openai_compatible=openai_compatible)
        try:
            body, endpoint = self._prepared_request(request, metrics)
            with self._http.stream("POST", endpoint, json=body) as response:
                metrics.mark("headers")
                if not response.is_success:
                    response.read()
                    self._check_response(response, reasoning=request.options.reasoning)
                self._check_stream_content(response)
                for line in response.iter_lines():
                    if piece := stream.feed(line):
                        yield ContentDelta(piece)
                    if stream.completed:
                        break
            yield self._complete(stream)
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
        async with aclosing(astream_text(self, messages, metrics)) as stream:
            async for piece in stream:
                yield piece

    async def agenerate(
        self, request: GenerationRequest, metrics: StreamMetrics | None = None,
    ) -> AsyncGenerator[GenerationEvent, None]:
        metrics = metrics or StreamMetrics()
        openai_compatible = self._settings.backend == "openai"
        stream = ChatStream(metrics, openai_compatible=openai_compatible)
        try:
            body, endpoint = self._prepared_request(request, metrics)
            async with self._async_http.stream("POST", endpoint, json=body) as response:
                metrics.mark("headers")
                if not response.is_success:
                    await response.aread()
                    self._check_response(response, reasoning=request.options.reasoning)
                self._check_stream_content(response)
                async for line in response.aiter_lines():
                    if piece := stream.feed(line):
                        yield ContentDelta(piece)
                    if stream.completed:
                        break
            yield self._complete(stream)
        except (httpx2.HTTPError, StreamServerError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            raise self._native_error(error, with_headers=metrics.headers is not None) from error

    def _complete(self, stream: ChatStream) -> GenerationCompleted:
        if not stream.completed:
            ending = "[DONE]" if self._settings.backend == "openai" else "chat.end"
            raise LLMStreamInterruptedError(f"LM Studio closed the SSE stream before sending {ending}.")
        return stream.completion(self.model)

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
            "trust_env": False,
        }

    def _server_root(self) -> str:
        return self._settings.generation_base_url.rstrip("/").removesuffix("/api/v1").removesuffix("/v1")

    def _chat_endpoint(self) -> str:
        if self._settings.backend == "openai":
            return f"{self._server_root()}/v1/chat/completions"
        return "chat"

    def _check_response(self, response: httpx2.Response, *, reasoning: ReasoningMode | None = None) -> None:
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
            and (reasoning or self.options.reasoning) is ReasoningMode.OFF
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
            "base_url": f"{self._server_root()}/v1",
            "api_key": s.api_key,
            "max_retries": s.max_retries,
            "timeout": httpx2.Timeout(
                connect=s.connect_timeout, read=s.read_timeout, write=s.connect_timeout, pool=s.connect_timeout,
            ),
        }

    def _prepared_request(self, generation: GenerationRequest, metrics: StreamMetrics) -> tuple[dict, str]:
        started = perf_counter() if metrics.inspector is not None else None
        request, endpoint = self._request(generation), self._chat_endpoint()
        if metrics.inspector is not None and started is not None:
            metrics.request_preparation_ms = (perf_counter() - started) * 1000
            effective_endpoint = endpoint if self._settings.backend == "openai" else f"{self._server_root()}/api/v1/{endpoint}"
            metrics.inspector.record_request(
                request, effective_endpoint, self._settings.backend, provider_id=self.model.provider_id,
            )
        return request, endpoint

    def _request(self, generation: GenerationRequest) -> dict[str, Any]:
        messages, options = generation.messages, generation.options
        request: dict[str, Any] = {"model": self.model.model_id, "stream": True}
        if options.temperature is not None:
            request["temperature"] = options.temperature
        compatible = self._settings.backend == "openai"
        if options.max_output_tokens is not None:
            request["max_tokens" if compatible else "max_output_tokens"] = options.max_output_tokens
        if compatible:
            request.update(messages=messages, stream_options={"include_usage": True})
            if options.reasoning is ReasoningMode.OFF:
                request["chat_template_kwargs"] = {"enable_thinking": False}
            return request
        if tuple(message.get("role") for message in messages) != ("system", "user"):
            raise LLMResponseError("LM Studio native chat requires one system message followed by one user message.")
        request.update(system_prompt=messages[0]["content"], input=messages[1]["content"], store=False)
        if options.reasoning is ReasoningMode.OFF:
            request["reasoning"] = "off"
        return request

    def check_model(self) -> tuple[bool, str]:
        """Return the legacy startup status and detail."""
        result = self.availability()
        return result.status is AvailabilityStatus.AVAILABLE, result.detail

    def availability(self) -> ModelAvailability:
        """Check the existing LM Studio model catalog without loading or generating."""
        requested = self.model.model_id
        try:
            advertised = [model.id for model in self._client.models.list().data]
        except Exception as exc:
            error = _translate_error(exc)
            return ModelAvailability(AvailabilityStatus.PROBE_FAILED, f"{error.message} {error.hint}".strip(), error)
        if requested in advertised:
            return ModelAvailability(AvailabilityStatus.AVAILABLE, f"model '{requested}' is loaded and ready")
        available = ", ".join(advertised[:5]) or "none"
        return ModelAvailability(
            AvailabilityStatus.MODEL_UNAVAILABLE,
            f"server is up, but '{requested}' is not loaded (available: {available})",
        )


LLMClient = LMStudioProvider
