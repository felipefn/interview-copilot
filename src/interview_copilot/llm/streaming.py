"""Decode LM Studio SSE frames and time their arrival at the client."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from math import isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..rag.inspection import GenerationInspection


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


class StreamServerError(RuntimeError):
    def __init__(self, detail: object) -> None:
        super().__init__("LM Studio sent an error event.")
        self.detail = detail


class ChatStream:
    def __init__(self, metrics: StreamMetrics, *, openai_compatible: bool = False) -> None:
        self.metrics = metrics
        self._openai_compatible = openai_compatible
        self._data: list[str] = []
        self._pending = ""
        self._thinking = False

    def feed(self, line: str) -> str:
        if line.startswith("data:"):
            self._data.append(line[5:].removeprefix(" "))
        if line or not self._data:
            return ""

        self.metrics.mark("sse")
        data = "\n".join(self._data)
        self._data.clear()
        if self._openai_compatible and data == "[DONE]":
            self.metrics.mark("total")
            return ""
        event = json.loads(data)
        if self._openai_compatible:
            return self._openai_event(event)
        kind = event["type"]
        match kind:
            case "chat.start":
                self.metrics.model_instance = event.get("model_instance_id")
            case "model_load.end":
                self.metrics.model_load = event.get("load_time_seconds")
            case "reasoning.delta":
                if event["content"]:
                    self.metrics.mark("reasoning")
            case "message.delta":
                return self._message_text(event["content"])
            case "error":
                raise StreamServerError(event["error"])
            case "chat.end":
                self.metrics.mark("total")
                stats = event.get("result", {}).get("stats", {})
                self.metrics.reasoning_tokens = stats.get("reasoning_output_tokens")
                self.metrics.input_tokens = stats.get("input_tokens")
                self.metrics.output_tokens = stats.get("total_output_tokens")
                if self.metrics.inspector is not None:
                    ttft = stats.get("time_to_first_token_seconds")
                    if type(ttft) in (float, int) and isfinite(ttft) and ttft >= 0:
                        self.metrics.backend_ttft_ms = ttft * 1000
        return ""

    def _openai_event(self, event: dict) -> str:
        if error := event.get("error"):
            raise StreamServerError(error)

        if self.metrics.model_instance is None and (model := event.get("model")):
            self.metrics.model_instance = model
        if usage := event.get("usage"):
            self.metrics.input_tokens = usage.get("prompt_tokens")
            self.metrics.output_tokens = usage.get("completion_tokens")
            details = usage.get("completion_tokens_details") or {}
            if (count := details.get("reasoning_tokens", usage.get("reasoning_tokens"))) is not None:
                self.metrics.reasoning_tokens = count

        choices = event.get("choices") or []
        if not choices:
            return ""
        delta = choices[0].get("delta") or {}
        if delta.get("reasoning_content") or delta.get("reasoning"):
            self.metrics.mark("reasoning")
        return self._message_text(delta.get("content") or "")

    def _message_text(self, text: str) -> str:
        visible = self._visible_text(text)
        if visible.strip():
            self.metrics.mark("visible")
        return visible

    def _visible_text(self, text: str) -> str:
        """Also hide inline thinking tags when a model emits them in message deltas."""
        self._pending += text
        visible: list[str] = []
        while self._pending:
            tag = "</think>" if self._thinking else "<think>"
            before, found, after = self._pending.partition(tag)
            if not found:
                keep = next((i for i in range(len(tag) - 1, 0, -1) if before.endswith(tag[:i])), 0)
                before, self._pending = (before[:-keep], before[-keep:]) if keep else (before, "")
            else:
                self._pending = after
                if self.metrics.inspector is not None:
                    self.metrics.inline_thinking_filtered = True

            if not self._thinking:
                visible.append(before)
            elif before:
                self.metrics.mark("reasoning")
            if not found:
                break
            self._thinking = not self._thinking
        return "".join(visible)
