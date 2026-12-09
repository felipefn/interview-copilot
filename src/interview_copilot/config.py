"""Runtime settings for the Interview Copilot.

Every value can be overridden with an environment variable, so the same code
works with any LM Studio installation or model without editing source files.

Environment variables
---------------------
IC_LMSTUDIO_BASE_URL   OpenAI-compatible base URL  (default http://127.0.0.1:1234/v1)
IC_LMSTUDIO_MODEL      Model id loaded in LM Studio (default qwen/qwen3.8-27b)
IC_LMSTUDIO_API_KEY    API key (LM Studio ignores it; default "lm-studio")
IC_TEMPERATURE         Sampling temperature           (default 0.4)
IC_MAX_TOKENS          Max tokens per completion      (default 384)
IC_TIMEOUT_CONNECT     Seconds to open a connection   (default 5.0)
IC_TIMEOUT_READ        Seconds of idle between tokens (default 120.0)
IC_MAX_RETRIES         Retries for transport errors   (default 1)
IC_DISABLE_THINKING    Ask Qwen to skip "thinking"    (default 1 / on)
IC_LMSTUDIO_BACKEND    native or openai               (default native)
IC_EMBEDDING_MODEL     Model for semantic search      (default text-embedding-nomic-embed-text-v1.5)
IC_EMBEDDING_BATCH_SIZE  Documents per request        (default 16)
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}
DEFAULT_EMBEDDING_MODEL = "text-embedding-nomic-embed-text-v1.5"
DEFAULT_EMBEDDING_BATCH_SIZE = 16


def _env_str(name: str, default: str) -> str:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip()


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        print(f"[config] ignoring invalid {name}={raw!r}; using {default}")
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"[config] ignoring invalid {name}={raw!r}; using {default}")
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    raw = raw.strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    print(f"[config] ignoring invalid {name}={raw!r}; using {str(default).lower()}")
    return default


@dataclass(frozen=True)
class Settings:
    """Where and how to reach the local LLM (LM Studio)."""

    base_url: str
    model: str
    api_key: str
    temperature: float
    max_tokens: int
    connect_timeout: float
    read_timeout: float
    max_retries: int
    disable_thinking: bool
    backend: str = "native"
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    embedding_batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE

    def __post_init__(self) -> None:
        if self.backend not in ("native", "openai"):
            raise ValueError("IC_LMSTUDIO_BACKEND must be 'native' or 'openai'.")

    @classmethod
    def from_env(cls, config_path: Path = Path("pyproject.toml")) -> Settings:
        """Read project settings, with environment variables taking precedence."""
        try:
            with config_path.open("rb") as file:
                config = tomllib.load(file).get("tool", {}).get("interview-copilot", {})
        except FileNotFoundError:
            config = {}
        return cls(
            base_url=_env_str("IC_LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1"),
            model=_env_str("IC_LMSTUDIO_MODEL", config.get("model", "qwen/qwen3.8-27b")),
            api_key=_env_str("IC_LMSTUDIO_API_KEY", "lm-studio"),
            temperature=_env_float("IC_TEMPERATURE", float(config.get("temperature", 0.4))),
            max_tokens=_env_int("IC_MAX_TOKENS", int(config.get("max_tokens", 384))),
            connect_timeout=_env_float("IC_TIMEOUT_CONNECT", 5.0),
            read_timeout=_env_float("IC_TIMEOUT_READ", 120.0),
            max_retries=_env_int("IC_MAX_RETRIES", 1),
            disable_thinking=_env_bool("IC_DISABLE_THINKING", True),
            backend=_env_str("IC_LMSTUDIO_BACKEND", "native"),
            embedding_model=_env_str("IC_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
            embedding_batch_size=_env_int("IC_EMBEDDING_BATCH_SIZE", DEFAULT_EMBEDDING_BATCH_SIZE),
        )
