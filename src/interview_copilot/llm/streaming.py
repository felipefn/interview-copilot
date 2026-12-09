"""Decode LM Studio SSE frames and time their arrival at the client."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field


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


class ChatStream:
    def __init__(self, metrics: StreamMetrics) -> None:
        self.metrics = metrics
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
        event = json.loads(data)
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
                text = self._visible_text(event["content"])
                if text.strip():
                    self.metrics.mark("visible")
                return text
            case "error":
                raise ValueError(event["error"]["message"])
            case "chat.end":
                self.metrics.mark("total")
                self.metrics.reasoning_tokens = event.get("result", {}).get("stats", {}).get("reasoning_output_tokens")
        return ""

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

            if not self._thinking:
                visible.append(before)
            elif before:
                self.metrics.mark("reasoning")
            if not found:
                break
            self._thinking = not self._thinking
        return "".join(visible)
