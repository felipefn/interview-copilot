"""Shared generation observations for CLI, Live, and Answer Inspector."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..rag.inspection import GenerationInspection
    from .provider import GenerationCompleted, TokenUsage


@dataclass(frozen=True, slots=True)
class CloudMetrics:
    input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    estimated_cost_usd: float | None
    session_estimated_cost_usd: float | None
    calls: int
    call_limit: int
    priced_calls: int

    def summary(self) -> str:
        def cost(value: float | None) -> str:
            return f"${value:.6f}" if value is not None else "unavailable"

        def count(value: int | None) -> str:
            return str(value) if value is not None else "unavailable"

        return (f"input={count(self.input_tokens)}  output={count(self.output_tokens)}  reasoning={count(self.reasoning_tokens)}  "
                f"estimated cost={cost(self.estimated_cost_usd)}  "
                f"session estimate={cost(self.session_estimated_cost_usd)} ({self.priced_calls}/{self.calls} priced)  "
                f"calls={self.calls}/{self.call_limit}")


@dataclass
class StreamMetrics:
    started_at: float = field(default_factory=time.perf_counter)
    headers: float | None = None
    sse: float | None = None
    reasoning: float | None = None
    visible: float | None = None
    total: float | None = None
    model_instance: str | None = None
    model_load: float | None = None
    reasoning_tokens: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    inspector: GenerationInspection | None = field(default=None, repr=False)
    fixed_question: str | None = field(default=None, repr=False)
    recent_question: str | None = field(default=None, repr=False)
    recent_answer: str | None = field(default=None, repr=False)
    request_preparation_ms: float | None = None
    backend_ttft_ms: float | None = None
    inline_thinking_filtered: bool = False
    completion: GenerationCompleted | None = None
    cloud: CloudMetrics | None = None

    def record_completion(self, event: GenerationCompleted) -> None:
        self.mark("total")
        self.completion = event
        self.record_usage(event.usage, reported_model=event.reported_model)
        self.backend_ttft_ms = event.inference.time_to_first_token_ms.value
        self.model_load = event.inference.model_load_seconds.value

    def record_usage(self, usage: TokenUsage, *, reported_model: str | None) -> None:
        self.model_instance = reported_model
        self.input_tokens = usage.input.value
        self.output_tokens = usage.output.value
        self.reasoning_tokens = usage.reasoning.value

    def mark(self, name: str) -> None:
        if getattr(self, name) is None:
            setattr(self, name, time.perf_counter() - self.started_at)

    def summary(self) -> str:
        summary = (
            f"first token={seconds(self.visible)}  total={seconds(self.total)}  "
            f"headers={seconds(self.headers)}  first SSE={seconds(self.sse)}  "
            f"first reasoning={seconds(self.reasoning)}"
        )
        if self.reasoning_tokens is not None:
            summary += f"  reasoning tokens={self.reasoning_tokens}"
        return summary


TIMING_FIELDS = ("headers", "sse", "reasoning", "visible", "total")


def seconds(value: float | None) -> str:
    return f"{value:.3f}s" if value is not None else "n/a"
