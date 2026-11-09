"""Streaming client for a local OpenAI-compatible server (LM Studio)."""

from .client import (
    LLMClient,
    LLMConnectionError,
    LLMError,
    LLMHttpError,
    LLMTimeoutError,
)

__all__ = [
    "LLMClient",
    "LLMConnectionError",
    "LLMError",
    "LLMHttpError",
    "LLMTimeoutError",
]
