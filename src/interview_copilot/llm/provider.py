"""Provider-independent contract for answer generation."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator, Sequence
from contextlib import aclosing, closing
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from .errors import LLMError
from .prompts import Message

if TYPE_CHECKING:
    from .metrics import StreamMetrics


class ExecutionLocation(StrEnum):
    LOCAL = "local"
    REMOTE = "remote"


class ReasoningMode(StrEnum):
    DEFAULT = "default"
    OFF = "off"


@dataclass(frozen=True, slots=True)
class ModelIdentity:
    provider_id: str
    model_id: str


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    """Capabilities of the selected provider/model path.

    Optional telemetry, reasoning control and tokenizer describe what the
    integration can support, subject to the model and runtime environment.
    A missing limit means it is unknown. A request cap is not a model limit.
    """

    execution: ExecutionLocation
    streaming: bool
    cancellation: bool
    context_window: int | None = None
    output_limit: int | None = None
    explicit_reasoning_control: bool = False
    tokenizer: bool = False
    token_usage: bool = False
    inference_metrics: bool = False


@dataclass(frozen=True, slots=True)
class GenerationOptions:
    temperature: float | None = None
    max_output_tokens: int | None = None
    reasoning: ReasoningMode = ReasoningMode.DEFAULT


@dataclass(frozen=True, slots=True)
class GenerationRequest:
    """Messages already prepared by the caller, including any grounding context."""

    messages: Sequence[Message]
    options: GenerationOptions


class AvailabilityStatus(StrEnum):
    AVAILABLE = "available"
    MODEL_UNAVAILABLE = "model_unavailable"
    PROBE_FAILED = "probe_failed"


@dataclass(frozen=True, slots=True)
class ModelAvailability:
    status: AvailabilityStatus
    detail: str
    error: LLMError | None = None


class MetricSource(StrEnum):
    MEASURED = "measured"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class Metric[T: (int, float)]:
    value: T | None = None
    source: MetricSource = MetricSource.UNAVAILABLE

    def __post_init__(self) -> None:
        if (self.value is None) != (self.source is MetricSource.UNAVAILABLE):
            raise ValueError("metric value must be present for measured and estimated metrics")


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input: Metric[int] = field(default_factory=Metric)
    output: Metric[int] = field(default_factory=Metric)
    reasoning: Metric[int] = field(default_factory=Metric)


@dataclass(frozen=True, slots=True)
class InferenceMetrics:
    time_to_first_token_ms: Metric[float] = field(default_factory=Metric)
    model_load_seconds: Metric[float] = field(default_factory=Metric)


@dataclass(frozen=True, slots=True)
class ContentDelta:
    text: str


@dataclass(frozen=True, slots=True)
class GenerationCompleted:
    model: ModelIdentity
    reported_model: str | None = None
    usage: TokenUsage = field(default_factory=TokenUsage)
    inference: InferenceMetrics = field(default_factory=InferenceMetrics)


type GenerationEvent = ContentDelta | GenerationCompleted


class GenerationProvider(Protocol):
    """A model-bound provider.

    Streams yield visible content and one terminal event on success. Failures
    raise LLMError. Closing the stream or cancelling its async consumer releases
    the request without a terminal event. Server-side cancellation is best effort.
    The availability probe is synchronous and must not generate or load models.
    """

    @property
    def model(self) -> ModelIdentity: ...

    @property
    def options(self) -> GenerationOptions: ...

    @property
    def capabilities(self) -> ProviderCapabilities: ...

    def availability(self) -> ModelAvailability: ...

    def generate(
        self, request: GenerationRequest, metrics: StreamMetrics | None = None,
    ) -> Generator[GenerationEvent, None, None]: ...

    def agenerate(
        self, request: GenerationRequest, metrics: StreamMetrics | None = None,
    ) -> AsyncGenerator[GenerationEvent, None]: ...

    def close(self) -> None: ...

    async def aclose(self) -> None: ...


def stream_text(
    provider: GenerationProvider, messages: Sequence[Message], metrics: StreamMetrics | None = None,
) -> Generator[str, None, None]:
    with closing(provider.generate(GenerationRequest(messages, provider.options), metrics)) as stream:
        for event in stream:
            if isinstance(event, ContentDelta):
                if metrics is not None and event.text.strip():
                    metrics.mark("visible")
                yield event.text
            elif metrics is not None:
                metrics.record_completion(event)


async def astream_text(
    provider: GenerationProvider, messages: Sequence[Message], metrics: StreamMetrics | None = None,
) -> AsyncGenerator[str, None]:
    async with aclosing(provider.agenerate(GenerationRequest(messages, provider.options), metrics)) as stream:
        async for event in stream:
            if isinstance(event, ContentDelta):
                if metrics is not None and event.text.strip():
                    metrics.mark("visible")
                yield event.text
            elif metrics is not None:
                metrics.record_completion(event)
