"""Text generation using OpenAI's Responses API."""

from __future__ import annotations

import os
import re
from collections.abc import AsyncGenerator, Generator, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from functools import cached_property
from threading import Lock
from typing import cast

import httpx2
import openai
from openai.types.responses import ResponseStreamEvent
from openai.types.responses.easy_input_message_param import EasyInputMessageParam
from openai.types.responses.response_create_params import ResponseCreateParamsStreaming

from ..config import OPENAI_BASE_URL, OPENAI_PROVIDER, Settings
from .cloud import CloudSharing
from .errors import LLMError
from .metrics import CloudMetrics, StreamMetrics
from .prompts import Message
from .provider import (
    AvailabilityStatus, ContentDelta, ExecutionLocation, GenerationCompleted, GenerationEvent,
    GenerationOptions, GenerationRequest, Metric, MetricSource, ModelAvailability, ModelIdentity,
    ProviderCapabilities, ReasoningMode, TokenUsage, astream_text, stream_text,
)


@dataclass(frozen=True, slots=True)
class ModelSpec:
    context_window: int
    output_limit: int
    supports_reasoning_off: bool
    input_usd: float
    cached_input_usd: float
    output_usd: float


# Standard USD per million tokens, verified against the OpenAI model pages.
_GPT_54_MINI = ModelSpec(400_000, 128_000, True, 0.75, 0.075, 4.50)
_GPT_52 = ModelSpec(400_000, 128_000, True, 1.75, 0.175, 14.00)
_SPECS = {
    "gpt-5.4-mini": _GPT_54_MINI, "gpt-5.4-mini-2026-03-17": _GPT_54_MINI,
    "gpt-5.2": _GPT_52, "gpt-5.2-2025-12-11": _GPT_52,
}


def context_window(model: str) -> int | None:
    spec = _SPECS.get(model)
    return spec.context_window if spec else None


_MESSAGES = {
    "credential_missing": "OpenAI API key is missing.",
    "authentication_failed": "OpenAI rejected the API key. Verify or replace the credential.",
    "permission_denied": "OpenAI denied access. Check your project and key permissions.",
    "model_unavailable": "The selected model is unavailable to this OpenAI project.",
    "invalid_model": "Enter a valid OpenAI model ID.",
    "connection_failed": "Could not connect to OpenAI.",
    "timeout": "The OpenAI request timed out.",
    "quota_exhausted": "The OpenAI project reached its quota or spending limit.",
    "rate_limited": "The OpenAI project is rate limited.",
    "request_rejected": "OpenAI rejected the generation parameters or request.",
    "server_error": "OpenAI reported a service or generation error.",
    "invalid_response": "OpenAI returned an invalid response.",
    "stream_interrupted": "The OpenAI stream ended before confirmation. Any partial answer is incomplete.",
    "incomplete": "OpenAI stopped before completing the answer.",
    "output_limit": "OpenAI reached the output token limit before completing the answer.",
    "filtered": "OpenAI filtered or refused the answer.",
    "call_limit": "This session reached its OpenAI generation call limit.",
}


class OpenAIError(LLMError):
    def __init__(self, code: str) -> None:
        super().__init__(_MESSAGES[code])
        self.code = f"openai_{code}"


def _api_failure(code: object = None, status: int | None = None) -> OpenAIError:
    if status == 401 or code in ("invalid_api_key", "authentication_error"):
        return OpenAIError("authentication_failed")
    if status == 404 or code == "model_not_found":
        return OpenAIError("model_unavailable")
    if status == 403:
        return OpenAIError("permission_denied")
    if code in ("insufficient_quota", "billing_hard_limit_reached", "credit_balance_exhausted",
                "organization_usage_limit_exceeded"):
        return OpenAIError("quota_exhausted")
    if status == 429 or code in ("rate_limit_exceeded", "rate_limit_error"):
        return OpenAIError("rate_limited")
    if status in (400, 422) or code in ("invalid_prompt", "invalid_request_error"):
        return OpenAIError("request_rejected")
    return OpenAIError("server_error")


def _safe_failure(error: Exception, *, streaming: bool = False) -> OpenAIError:
    if isinstance(error, (openai.APITimeoutError, httpx2.TimeoutException)):
        return OpenAIError("timeout")
    if isinstance(error, (openai.APIConnectionError, httpx2.TransportError)):
        return OpenAIError("stream_interrupted" if streaming else "connection_failed")
    if isinstance(error, openai.APIStatusError):
        return _api_failure(error.code, error.status_code)
    if isinstance(error, openai.APIError) and not isinstance(error, openai.APIResponseValidationError):
        return _api_failure(error.code)
    return OpenAIError("invalid_response")


_SDK_ERRORS = (openai.OpenAIError, httpx2.HTTPError, ValueError, TypeError, AttributeError, KeyError)


def _token(value: object) -> Metric[int]:
    return Metric(value, MetricSource.MEASURED) if type(value) is int and value >= 0 else Metric()


class _ResponseStream:
    def __init__(self, model: ModelIdentity, metrics: StreamMetrics) -> None:
        self.model = model
        self.metrics = metrics
        self.cost: float | None = None
        self.refused = False

    def consume(self, event: ResponseStreamEvent) -> GenerationEvent | None:
        self.metrics.mark("sse")
        match event.type:
            case "response.output_text.delta":
                if event.delta.strip():
                    self.metrics.mark("visible")
                return ContentDelta(event.delta)
            case "response.refusal.delta" | "response.refusal.done":
                self.refused = True
            case "error":
                raise _api_failure(event.code)
            case "response.completed" | "response.incomplete" | "response.failed":
                response = event.response
                usage = response.usage
                reported = response.model
                tokens = TokenUsage(
                    _token(usage.input_tokens if usage else None),
                    _token(usage.output_tokens if usage else None),
                    _token(getattr(getattr(usage, "output_tokens_details", None), "reasoning_tokens", None) if usage else None),
                )
                self.metrics.record_usage(tokens, reported_model=reported)
                # Unknown rates or tiers cannot be priced reliably.
                spec = _SPECS.get(reported)
                if (spec and getattr(response, "service_tier", None) in (None, "default")
                        and tokens.input.value is not None and tokens.output.value is not None):
                    cached = _token(getattr(getattr(usage, "input_tokens_details", None), "cached_tokens", None)).value or 0
                    cached = min(cached, tokens.input.value)
                    self.cost = ((tokens.input.value - cached) * spec.input_usd + cached * spec.cached_input_usd
                                 + tokens.output.value * spec.output_usd) / 1_000_000
                if event.type == "response.failed":
                    raise _api_failure(response.error.code if response.error else None)
                if event.type == "response.incomplete":
                    reason = response.incomplete_details.reason if response.incomplete_details else None
                    raise OpenAIError({"max_output_tokens": "output_limit", "content_filter": "filtered"}.get(reason, "incomplete"))
                if response.status != "completed":
                    raise OpenAIError("invalid_response")
                if self.refused or any(
                    part.type == "refusal"
                    for item in (response.output or ()) if item.type == "message" for part in item.content
                ):
                    raise OpenAIError("filtered")
                return GenerationCompleted(self.model, reported, tokens)
        return None


class OpenAIProvider:
    def __init__(self, settings: Settings, sharing: CloudSharing = CloudSharing(), *, api_key: str | None = None) -> None:
        self._settings = settings
        self._sharing = sharing
        self._key = (os.environ.get("OPENAI_API_KEY", "") if api_key is None else api_key).strip()
        self._lock = Lock()
        self._calls = 0
        self._priced_calls = 0
        self._estimated_cost = 0.0

    @property
    def model(self) -> ModelIdentity:
        return ModelIdentity(OPENAI_PROVIDER, self._settings.model)

    @property
    def capabilities(self) -> ProviderCapabilities:
        spec = _SPECS.get(self.model.model_id)
        return ProviderCapabilities(
            ExecutionLocation.REMOTE, streaming=True, cancellation=True,
            context_window=spec.context_window if spec else None,
            output_limit=spec.output_limit if spec else None,
            explicit_reasoning_control=spec.supports_reasoning_off if spec else False,
            token_usage=True,
        )

    @property
    def options(self) -> GenerationOptions:
        return GenerationOptions(max_output_tokens=self._settings.max_tokens,
                                 reasoning=ReasoningMode.OFF if self._settings.disable_thinking else ReasoningMode.DEFAULT)

    def _validate_connection(self) -> None:
        if not self._key:
            raise OpenAIError("credential_missing")
        if not self._key.isascii() or any(not 33 <= ord(char) <= 126 for char in self._key):
            raise OpenAIError("authentication_failed")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]*", self.model.model_id):
            raise OpenAIError("invalid_model")

    @cached_property
    def _timeout(self) -> httpx2.Timeout:
        return httpx2.Timeout(self._settings.read_timeout, connect=self._settings.connect_timeout)

    @cached_property
    def _sync(self) -> openai.OpenAI:
        return openai.OpenAI(api_key=self._key, base_url=OPENAI_BASE_URL, max_retries=0, timeout=self._timeout,
                             http_client=httpx2.Client(trust_env=False, follow_redirects=False))

    @cached_property
    def _async(self) -> openai.AsyncOpenAI:
        return openai.AsyncOpenAI(api_key=self._key, base_url=OPENAI_BASE_URL, max_retries=0, timeout=self._timeout,
                                  http_client=httpx2.AsyncClient(trust_env=False, follow_redirects=False))

    def close(self) -> None:
        if (client := self.__dict__.pop("_sync", None)) is not None:
            client.close()

    async def aclose(self) -> None:
        if (client := self.__dict__.pop("_async", None)) is not None:
            await client.close()

    def availability(self) -> ModelAvailability:
        try:
            self._validate_connection()
            if self._sync.models.retrieve(self.model.model_id, timeout=5.0).id != self.model.model_id:
                raise OpenAIError("invalid_response")
        except OpenAIError as error:
            failure = error
        except _SDK_ERRORS as error:
            failure = _safe_failure(error)
        else:
            return ModelAvailability(AvailabilityStatus.AVAILABLE, "OpenAI returned the selected model. Generation was not tested.")
        status = (AvailabilityStatus.MODEL_UNAVAILABLE if failure.code == "openai_model_unavailable"
                  else AvailabilityStatus.PROBE_FAILED)
        return ModelAvailability(status, failure.message, failure)

    def _body(self, request: GenerationRequest) -> ResponseCreateParamsStreaming:
        self._sharing.require_question()
        self._validate_connection()
        configured = self._settings.max_tokens
        requested = request.options.max_output_tokens
        limit = configured if requested is None else min(configured, requested)
        if limit < 16:
            raise OpenAIError("request_rejected")
        messages: list[EasyInputMessageParam] = []
        for message in request.messages:
            role, content = message["role"], message["content"]
            if role not in ("user", "assistant", "system", "developer") or not isinstance(content, str):
                raise OpenAIError("request_rejected")
            messages.append(cast(EasyInputMessageParam, {"role": role, "content": content}))
        body: ResponseCreateParamsStreaming = {
            "model": self.model.model_id, "input": messages, "stream": True,
            "store": False, "max_output_tokens": limit,
        }
        if self.model.model_id in _SPECS:
            body["service_tier"] = "default"
        if self.capabilities.explicit_reasoning_control and request.options.reasoning is ReasoningMode.OFF:
            body["reasoning"] = {"effort": "none"}
        return body

    def _reserve(self) -> None:
        with self._lock:
            if self._calls >= self._settings.openai_max_calls:
                raise OpenAIError("call_limit")
            self._calls += 1

    def _record_attempt(self, stream: _ResponseStream) -> None:
        metrics = stream.metrics
        metrics.mark("total")
        with self._lock:
            if stream.cost is not None:
                self._priced_calls += 1
                self._estimated_cost += stream.cost
            metrics.cloud = CloudMetrics(
                metrics.input_tokens, metrics.output_tokens, metrics.reasoning_tokens,
                stream.cost, self._estimated_cost if self._priced_calls else None,
                self._calls, self._settings.openai_max_calls, self._priced_calls,
            )

    def generate(self, request: GenerationRequest, metrics: StreamMetrics | None = None) -> Generator[GenerationEvent, None, None]:
        body = self._body(request)
        consumer = _ResponseStream(self.model, metrics or StreamMetrics())
        self._reserve()
        completion = None
        try:
            with self._sync.responses.create(**body) as events:
                consumer.metrics.mark("headers")
                for event in events:
                    value = consumer.consume(event)
                    if isinstance(value, GenerationCompleted):
                        completion = value
                        break
                    if value is not None:
                        yield value
            if completion is None:
                raise OpenAIError("stream_interrupted")
        except _SDK_ERRORS as error:
            raise _safe_failure(error, streaming=consumer.metrics.headers is not None) from None
        finally:
            self._record_attempt(consumer)
        yield completion

    async def agenerate(self, request: GenerationRequest, metrics: StreamMetrics | None = None) -> AsyncGenerator[GenerationEvent, None]:
        body = self._body(request)
        consumer = _ResponseStream(self.model, metrics or StreamMetrics())
        self._reserve()
        completion = None
        try:
            async with await self._async.responses.create(**body) as events:
                consumer.metrics.mark("headers")
                async for event in events:
                    value = consumer.consume(event)
                    if isinstance(value, GenerationCompleted):
                        completion = value
                        break
                    if value is not None:
                        yield value
            if completion is None:
                raise OpenAIError("stream_interrupted")
        except _SDK_ERRORS as error:
            raise _safe_failure(error, streaming=consumer.metrics.headers is not None) from None
        finally:
            self._record_attempt(consumer)
        yield completion

    def stream_messages(self, messages: Sequence[Message], metrics: StreamMetrics | None = None) -> Generator[str, None, None]:
        yield from stream_text(self, messages, metrics, authorized_cloud=True)

    async def astream_messages(self, messages: Sequence[Message], metrics: StreamMetrics | None = None) -> AsyncGenerator[str, None]:
        async with aclosing(astream_text(self, messages, metrics, authorized_cloud=True)) as stream:
            async for piece in stream:
                yield piece
