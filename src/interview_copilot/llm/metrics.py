"""Shared generation observations for CLI, Live, and Answer Inspector."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..rag.inspection import GenerationInspection
    from .provider import GenerationCompleted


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
    request_preparation_ms: float | None = None
    backend_ttft_ms: float | None = None
    inline_thinking_filtered: bool = False
    completion: GenerationCompleted | None = None

    def record_completion(self, event: GenerationCompleted) -> None:
        self.mark("total")
        self.completion = event
        self.model_instance = event.reported_model
        self.input_tokens = event.usage.input.value
        self.output_tokens = event.usage.output.value
        self.reasoning_tokens = event.usage.reasoning.value
        self.backend_ttft_ms = event.inference.time_to_first_token_ms.value
        self.model_load = event.inference.model_load_seconds.value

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
