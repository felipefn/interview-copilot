"""Text generation using the Claude API (official Anthropic SDK)."""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator, Generator, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from functools import cached_property
from threading import Lock
from typing import Any

import anthropic
import httpx2

from ..config import ANTHROPIC_PROVIDER, Settings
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
    output_limit: int | None
    thinking_off: str | None  # The thinking type that skips reasoning, when the model has one.
    input_usd: float
    output_usd: float


# Standard USD per million tokens from the Claude API price list (cached 2026-11-03).
_SPECS = {
    "claude-haiku-5-5": ModelSpec(1_000_000, None, "disabled", 0.10, 0.50),
    "claude-sonnet-5-5": ModelSpec(1_000_000, 128_000, "between_tools", 2.00, 10.00),
    "claude-opus-5-5": ModelSpec(1_000_000, 128_000, None, 4.00, 20.00),
}
# Server-side refusal fallback for the models that support the "default" form.
_FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def context_window(model: str) -> int | None:
    spec = _SPECS.get(model)
    return spec.context_window if spec else None


_MESSAGES = {
    "credential_missing": "No Claude API credential. Save an API key or run `ant auth login`.",
    "authentication_failed": "The Claude API rejected the credential. Verify or replace it.",
    "permission_denied": "The Claude API denied access. Check the workspace and key permissions.",
    "model_unavailable": "The selected Claude model is unavailable to this account.",
    "invalid_model": "Enter a valid Claude model ID.",
    "connection_failed": "Could not connect to the Claude API.",
    "timeout": "The Claude API request timed out.",
    "quota_exhausted": "The Claude API account has no credit left or reached its spend limit. Add credits under Billing in the Claude Console.",
    "rate_limited": "The Claude API account is rate limited.",
    "overloaded": "The Claude API is temporarily overloaded. Try again shortly.",
    "request_rejected": "The Claude API rejected the generation parameters or request.",
    "server_error": "The Claude API reported a service or generation error.",
    "invalid_response": "The Claude API returned an invalid response.",
    "stream_interrupted": "The Claude API stream ended before completion. Any partial answer is incomplete.",
    "incomplete": "Claude stopped before completing the answer.",
    "output_limit": "Claude reached the output token limit before completing the answer.",
    "filtered": "Claude declined to answer this request.",
    "call_limit": "This session reached its Claude API generation call limit.",
}


class AnthropicError(LLMError):
    def __init__(self, code: str) -> None:
        super().__init__(_MESSAGES[code])
        self.code = f"anthropic_{code}"


def _safe_failure(error: Exception, *, streaming: bool = False) -> AnthropicError:
    if isinstance(error, AnthropicError):
        return error
    if isinstance(error, (anthropic.APITimeoutError, httpx2.TimeoutException)):
        return AnthropicError("timeout")
    if isinstance(error, (anthropic.APIConnectionError, httpx2.TransportError)):
        return AnthropicError("stream_interrupted" if streaming else "connection_failed")
    # Spend limits subclass RateLimitError, so they are checked first.
    if isinstance(error, (anthropic.ContractSpendLimitReachedError, anthropic.EnforcedSpendLimitReachedError,
                          anthropic.PaymentRequiredError)):
        return AnthropicError("quota_exhausted")
    # With no key, env variable or `ant auth login` profile the SDK raises CredentialsError or this TypeError.
    if isinstance(error, anthropic.CredentialsError) or (
            isinstance(error, TypeError) and "authentication method" in str(error)):
        return AnthropicError("credential_missing")
    if isinstance(error, anthropic.AuthenticationError):
        return AnthropicError("authentication_failed")
    if isinstance(error, anthropic.PermissionDeniedError):
        return AnthropicError("permission_denied")
    if isinstance(error, anthropic.NotFoundError):
        return AnthropicError("model_unavailable")
    if isinstance(error, anthropic.RateLimitError):
        return AnthropicError("rate_limited")
    if isinstance(error, anthropic.OverloadedError):
        return AnthropicError("overloaded")
    if isinstance(error, anthropic.BadRequestError):
        # The API reports an empty prepaid balance as a 400 with this text.
        return AnthropicError("quota_exhausted" if "credit balance" in str(error).lower() else "request_rejected")
    if isinstance(error, anthropic.APIStatusError):
        return AnthropicError("server_error")
    return AnthropicError("invalid_response")


_SDK_ERRORS = (anthropic.AnthropicError, httpx2.HTTPError, ValueError, TypeError, AttributeError, KeyError)


def _token(value: object) -> Metric[int]:
    return Metric(value, MetricSource.MEASURED) if type(value) is int and value >= 0 else Metric()


class _MessageStream:
    def __init__(self, model: ModelIdentity, metrics: StreamMetrics) -> None:
        self.model = model
        self.metrics = metrics
        self.cost: float | None = None
        self.reported: str | None = None
        self.input_tokens: int | None = None
        self.output_tokens: int | None = None
        self.stop_reason: str | None = None

    def consume(self, event: Any) -> GenerationEvent | None:
        self.metrics.mark("sse")
        match event.type:
            case "message_start":
                self.reported = event.message.model
                self.input_tokens = event.message.usage.input_tokens
            case "content_block_delta" if event.delta.type == "text_delta":
                if event.delta.text.strip():
                    self.metrics.mark("visible")
                return ContentDelta(event.delta.text)
            case "message_delta":
                self.stop_reason = event.delta.stop_reason
                # Usage on message_delta is cumulative for the whole message.
                self.output_tokens = event.usage.output_tokens
                if event.usage.input_tokens is not None:
                    self.input_tokens = event.usage.input_tokens
            case "message_stop":
                tokens = TokenUsage(_token(self.input_tokens), _token(self.output_tokens))
                self.metrics.record_usage(tokens, reported_model=self.reported)
                spec = _SPECS.get(self.reported or "")
                if spec and tokens.input.value is not None and tokens.output.value is not None:
                    self.cost = (tokens.input.value * spec.input_usd + tokens.output.value * spec.output_usd) / 1_000_000
                match self.stop_reason:
                    case "end_turn" | "stop_sequence":
                        return GenerationCompleted(self.model, self.reported, tokens)
                    case "max_tokens":
                        raise AnthropicError("output_limit")
                    case "refusal":
                        raise AnthropicError("filtered")
                    case _:
                        raise AnthropicError("incomplete")
        return None


class AnthropicProvider:
    def __init__(self, settings: Settings, sharing: CloudSharing = CloudSharing(), *, api_key: str | None = None) -> None:
        self._settings = settings
        self._sharing = sharing
        # An empty key falls back to ANTHROPIC_API_KEY or an `ant auth login` profile.
        self._key = (api_key or "").strip() or None
        self._lock = Lock()
        self._calls = 0
        self._priced_calls = 0
        self._estimated_cost = 0.0

    @property
    def model(self) -> ModelIdentity:
        return ModelIdentity(ANTHROPIC_PROVIDER, self._settings.model)

    @property
    def capabilities(self) -> ProviderCapabilities:
        spec = _SPECS.get(self.model.model_id)
        return ProviderCapabilities(
            ExecutionLocation.REMOTE, streaming=True, cancellation=True,
            context_window=spec.context_window if spec else None,
            output_limit=spec.output_limit if spec else None,
            explicit_reasoning_control=bool(spec and spec.thinking_off),
            token_usage=True,
        )

    @property
    def options(self) -> GenerationOptions:
        return GenerationOptions(max_output_tokens=self._settings.max_tokens,
                                 reasoning=ReasoningMode.OFF if self._settings.disable_thinking else ReasoningMode.DEFAULT)

    def _validate_connection(self) -> None:
        if self._key is not None and (not self._key.isascii() or any(not 33 <= ord(char) <= 126 for char in self._key)):
            raise AnthropicError("authentication_failed")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]*", self.model.model_id):
            raise AnthropicError("invalid_model")

    @cached_property
    def _timeout(self) -> httpx2.Timeout:
        return httpx2.Timeout(self._settings.read_timeout, connect=self._settings.connect_timeout)

    @cached_property
    def _sync(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(api_key=self._key, max_retries=0, timeout=self._timeout)

    @cached_property
    def _async(self) -> anthropic.AsyncAnthropic:
        return anthropic.AsyncAnthropic(api_key=self._key, max_retries=0, timeout=self._timeout)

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
                raise AnthropicError("invalid_response")
        except _SDK_ERRORS + (AnthropicError,) as error:
            failure = _safe_failure(error)
        else:
            return ModelAvailability(AvailabilityStatus.AVAILABLE, "The Claude API returned the selected model. Generation was not tested.")
        status = (AvailabilityStatus.MODEL_UNAVAILABLE if failure.code == "anthropic_model_unavailable"
                  else AvailabilityStatus.PROBE_FAILED)
        return ModelAvailability(status, failure.message, failure)

    def _body(self, request: GenerationRequest) -> dict[str, Any]:
        self._sharing.require_question()
        self._validate_connection()
        configured = self._settings.max_tokens
        requested = request.options.max_output_tokens
        limit = configured if requested is None else min(configured, requested)
        if limit < 16:
            raise AnthropicError("request_rejected")
        system: list[str] = []
        messages: list[dict[str, str]] = []
        for message in request.messages:
            role, content = message["role"], message["content"]
            if not isinstance(content, str):
                raise AnthropicError("request_rejected")
            if role in ("system", "developer"):
                system.append(content)
            elif role in ("user", "assistant"):
                messages.append({"role": role, "content": content})
            else:
                raise AnthropicError("request_rejected")
        model = self.model.model_id
        # Short spoken answers: low effort keeps the first word fast.
        body: dict[str, Any] = {"model": model, "max_tokens": limit, "messages": messages,
                                "output_config": {"effort": "low"}}
        if system:
            body["system"] = "\n\n".join(system)
        spec = _SPECS.get(model)
        thinking_off = spec.thinking_off if spec and request.options.reasoning is ReasoningMode.OFF else None
        if thinking_off:
            body["thinking"] = {"type": thinking_off}
        # shortcut: a mid-stream fallback restarts the answer after text already shown; rare for interview answers.
        elif model in _FALLBACK_MODELS:
            body["betas"] = [_FALLBACK_BETA]
            body["fallbacks"] = "default"
        return body

    def _reserve(self) -> None:
        with self._lock:
            if self._calls >= self._settings.openai_max_calls:
                raise AnthropicError("call_limit")
            self._calls += 1

    def _record_attempt(self, stream: _MessageStream) -> None:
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

    @staticmethod
    def _create(client: anthropic.Anthropic | anthropic.AsyncAnthropic, body: dict[str, Any]) -> Any:
        messages = client.beta.messages if "betas" in body else client.messages
        return messages.create(**body, stream=True)

    def generate(self, request: GenerationRequest, metrics: StreamMetrics | None = None) -> Generator[GenerationEvent, None, None]:
        body = self._body(request)
        consumer = _MessageStream(self.model, metrics or StreamMetrics())
        self._reserve()
        completion = None
        try:
            with self._create(self._sync, body) as events:
                consumer.metrics.mark("headers")
                for event in events:
                    value = consumer.consume(event)
                    if isinstance(value, GenerationCompleted):
                        completion = value
                        break
                    if value is not None:
                        yield value
            if completion is None:
                raise AnthropicError("stream_interrupted")
        except _SDK_ERRORS as error:
            raise _safe_failure(error, streaming=consumer.metrics.headers is not None) from None
        finally:
            self._record_attempt(consumer)
        yield completion

    async def agenerate(self, request: GenerationRequest, metrics: StreamMetrics | None = None) -> AsyncGenerator[GenerationEvent, None]:
        body = self._body(request)
        consumer = _MessageStream(self.model, metrics or StreamMetrics())
        self._reserve()
        completion = None
        try:
            async with await self._create(self._async, body) as events:
                consumer.metrics.mark("headers")
                async for event in events:
                    value = consumer.consume(event)
                    if isinstance(value, GenerationCompleted):
                        completion = value
                        break
                    if value is not None:
                        yield value
            if completion is None:
                raise AnthropicError("stream_interrupted")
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
