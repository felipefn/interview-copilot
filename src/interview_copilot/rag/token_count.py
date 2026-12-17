"""Count RAG prompts with the loaded generation model when possible."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from math import ceil, isfinite
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlsplit

import httpx2

from ..config import Settings, is_http_loopback
from ..llm.prompts import Message

from .inspection import current_inspection

if TYPE_CHECKING:
    from lmstudio import LLM

DEFAULT_ESTIMATE_BYTES_PER_TOKEN = 4.0
_LEXICAL_UNIT = re.compile(r"[A-Za-z]+|[0-9]{1,3}|[^A-Za-z0-9\s]")


class TokenCounter(Protocol):
    @property
    def method(self) -> str: ...

    def count_text(self, text: str) -> int: ...

    def count_messages(self, messages: Sequence[Message]) -> int: ...


class TokenizerUnavailable(RuntimeError):
    """The selected SDK tokenizer could not finish counting this prompt."""


@dataclass(frozen=True, slots=True)
class EstimatedTokenCounter:
    bytes_per_token: float = DEFAULT_ESTIMATE_BYTES_PER_TOKEN

    def __post_init__(self) -> None:
        if not isfinite(self.bytes_per_token) or self.bytes_per_token <= 0:
            raise ValueError("estimated bytes per token must be positive and finite")

    @property
    def method(self) -> str:
        return f"estimate (UTF-8 bytes / {self.bytes_per_token:g}, lexical floor, chat framing allowance)"

    def count_text(self, text: str) -> int:
        return max(ceil(len(text.encode("utf-8")) / self.bytes_per_token),
                   sum(1 for _ in _LEXICAL_UNIT.finditer(text)))

    def count_messages(self, messages: Sequence[Message]) -> int:
        return 8 + sum(8 + self.count_text(message["content"]) for message in messages)


@dataclass(frozen=True, slots=True)
class LMStudioTokenCounter:
    model: LLM

    @property
    def method(self) -> str:
        return "LM Studio generation tokenizer and active chat template"

    def count_text(self, text: str) -> int:
        if not text:
            return 0
        try:
            return len(self.model.tokenize(text))
        except Exception as error:
            raise TokenizerUnavailable("LM Studio could not tokenize the supplied text") from error

    def count_messages(self, messages: Sequence[Message]) -> int:
        try:
            rendered = self.model.apply_prompt_template({"messages": list(messages)})
        except Exception as error:
            raise TokenizerUnavailable("LM Studio could not format the supplied message history") from error
        count = self.count_text(rendered)
        if (inspector := current_inspection()) is not None:
            inspector.rendered(messages, rendered)
        return count


@dataclass(frozen=True, slots=True)
class TokenRuntime:
    counter: TokenCounter
    context_window: int
    model_id: str
    fallback_reason: str | None = None


@contextmanager
def token_runtime(
    settings: Settings, *, window_cap: int | None, estimate_bytes_per_token: float,
) -> Iterator[TokenRuntime]:
    """Resolve the loaded instance and use its window, capped by any explicit limit."""
    estimator = EstimatedTokenCounter(estimate_bytes_per_token)
    if window_cap is not None and window_cap < 1:
        raise ValueError("context window must be positive")
    if settings.uses_cloud:
        from ..llm.anthropic_provider import context_window as claude_window
        from ..llm.openai_provider import context_window

        window = context_window(settings.model) or claude_window(settings.model) or 8192
        if window_cap is not None:
            window = min(window, window_cap)
        yield TokenRuntime(estimator, window, settings.model)
        return
    instance = _loaded_instance(settings)
    if instance is None and window_cap is None:
        raise ValueError("Cannot determine the loaded model's context window. Load the model or set --context-window.")

    model_id, window = instance if instance is not None else (settings.model, window_cap)
    assert window is not None
    if window_cap is not None:
        window = min(window, window_cap)
    endpoint = settings.generation_base_url
    if not is_http_loopback(endpoint):
        yield TokenRuntime(estimator, window, model_id, "SDK tokenization is enabled for local HTTP instances")
        return
    parsed = urlsplit(endpoint)
    try:
        import lmstudio
    except ImportError:
        yield TokenRuntime(estimator, window, model_id, "LM Studio SDK is not installed")
        return

    runtime = None
    reason = "exact tokenizer unavailable for the selected generation instance"
    with closing(lmstudio.Client(parsed.netloc)) as client:
        try:
            loaded = next((model for model in client.llm.list_loaded() if model.identifier == model_id), None)
            if loaded is not None:
                counter = LMStudioTokenCounter(loaded)
                # Check both operations before the builder starts committing excerpts.
                counter.count_messages(({"role": "user", "content": "Token counting probe."},))
                detected = loaded.get_context_length()
                if detected > 0:
                    runtime = TokenRuntime(counter, min(window, detected), model_id)
        except (lmstudio.LMStudioError, TokenizerUnavailable, OSError, ValueError):
            pass
        if runtime is not None:
            yield runtime
            return
    yield TokenRuntime(estimator, window, model_id, reason)


def _loaded_instance(settings: Settings) -> tuple[str, int] | None:
    root = settings.generation_base_url.rstrip("/").removesuffix("/api/v1").removesuffix("/v1")
    try:
        response = httpx2.get(
            f"{root}/api/v1/models", headers={"Authorization": f"Bearer {settings.api_key}"},
            timeout=settings.connect_timeout, trust_env=False,
        )
        response.raise_for_status()
        keyed = []
        for model in response.json()["models"]:
            if model["type"] != "llm":
                continue
            for entry in model["loaded_instances"]:
                window = entry.get("config", {}).get("context_length")
                if type(window) is not int or window <= 0:
                    continue
                if entry["id"] == settings.model:
                    return entry["id"], window
                if model["key"] == settings.model:
                    keyed.append((entry["id"], window))
        return min(keyed, key=lambda entry: (entry[1], entry[0])) if keyed else None
    except (httpx2.HTTPError, httpx2.InvalidURL, ValueError, TypeError, KeyError):
        return None
