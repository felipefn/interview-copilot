"""Decode LM Studio SSE frames and time their arrival at the client."""

from __future__ import annotations

import json
from math import isfinite

from .provider import GenerationCompleted, InferenceMetrics, Metric, MetricSource, ModelIdentity, TokenUsage

from .metrics import TIMING_FIELDS as TIMING_FIELDS, StreamMetrics as StreamMetrics, seconds as seconds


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
        self.completed = False

    def completion(self, model: ModelIdentity) -> GenerationCompleted:
        metrics = self.metrics
        return GenerationCompleted(
            model, metrics.model_instance,
            TokenUsage(
                _reported_count(metrics.input_tokens),
                _reported_count(metrics.output_tokens),
                _reported_count(metrics.reasoning_tokens),
            ),
            InferenceMetrics(_reported_duration(metrics.backend_ttft_ms), _reported_duration(metrics.model_load)),
        )

    def feed(self, line: str) -> str:
        if line.startswith("data:"):
            self._data.append(line[5:].removeprefix(" "))
        if line or not self._data:
            return ""

        self.metrics.mark("sse")
        data = "\n".join(self._data)
        self._data.clear()
        if self._openai_compatible and data == "[DONE]":
            self.completed = True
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
                self.completed = True
                self.metrics.mark("total")
                stats = event.get("result", {}).get("stats", {})
                self.metrics.reasoning_tokens = stats.get("reasoning_output_tokens")
                self.metrics.input_tokens = stats.get("input_tokens")
                self.metrics.output_tokens = stats.get("total_output_tokens")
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


def _reported_count(value: int | None) -> Metric[int]:
    if type(value) is int and value >= 0:
        return Metric(value, MetricSource.MEASURED)
    return Metric()


def _reported_duration(value: float | None) -> Metric[float]:
    if type(value) in (int, float) and isfinite(value) and value >= 0:
        return Metric(float(value), MetricSource.MEASURED)
    return Metric()
