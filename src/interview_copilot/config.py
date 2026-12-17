"""Runtime settings for the Interview Copilot.

Every value can be overridden with an environment variable, so the same code
works with any LM Studio installation or model without editing source files.

Environment variables
---------------------
IC_GENERATION_PROVIDER Generation provider (lm-studio by default, openai, or anthropic)
IC_GENERATION_MODEL    Generation model (LM Studio legacy model, GPT-5.4 mini or Claude Sonnet 5.5 by default)
OPENAI_API_KEY         OpenAI key for CLI use
ANTHROPIC_API_KEY      Claude API key for CLI use (or an `ant auth login` profile)
IC_OPENAI_MAX_OUTPUT_TOKENS  Cloud response cap for OpenAI and Claude (default 1024)
IC_OPENAI_MAX_CALLS    Cloud generation attempts per session (default 10)
IC_OPENAI_DISABLE_REASONING  Skip cloud reasoning when supported (default 1)
IC_GENERATION_BASE_URL Generation endpoint, overriding IC_LMSTUDIO_BASE_URL for generation
IC_LMSTUDIO_BASE_URL    LM Studio embeddings and legacy generation URL (default http://127.0.0.1:1234/v1)
IC_LMSTUDIO_MODEL       Legacy generation model (default qwen/qwen3.8-27b)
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
from urllib.parse import urlsplit

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}
LM_STUDIO_PROVIDER = "lm-studio"
OPENAI_PROVIDER = "openai"
DEFAULT_OPENAI_MODEL = "gpt-5.4-mini"
OPENAI_BASE_URL = "https://api.openai.com/v1"
ANTHROPIC_PROVIDER = "anthropic"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
ANTHROPIC_BASE_URL = "https://api.anthropic.com"
CLOUD_PROVIDERS = (OPENAI_PROVIDER, ANTHROPIC_PROVIDER)
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
DEFAULT_EMBEDDING_MODEL = "text-embedding-nomic-embed-text-v1.5"
DEFAULT_EMBEDDING_BATCH_SIZE = 16


def is_http_loopback(url: str) -> bool:
    endpoint = urlsplit(url)
    return endpoint.scheme == "http" and endpoint.hostname in LOOPBACK_HOSTS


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
    """Generation and local retrieval settings."""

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
    generation_provider: str = LM_STUDIO_PROVIDER
    generation_endpoint: str | None = None

    openai_max_calls: int = 10

    def __post_init__(self) -> None:
        if self.generation_provider not in (LM_STUDIO_PROVIDER, *CLOUD_PROVIDERS):
            raise ValueError("IC_GENERATION_PROVIDER must be 'lm-studio', 'openai' or 'anthropic'.")
        if self.uses_cloud and (not 16 <= self.max_tokens <= 128_000 or self.openai_max_calls < 1):
            raise ValueError("Cloud generation requires 16–128000 output tokens and a positive session call limit.")
        if self.backend not in ("native", "openai"):
            raise ValueError("IC_LMSTUDIO_BACKEND must be 'native' or 'openai'.")

    @property
    def uses_cloud(self) -> bool:
        return self.generation_provider in CLOUD_PROVIDERS

    @property
    def generation_base_url(self) -> str:
        if self.generation_provider == ANTHROPIC_PROVIDER:
            return ANTHROPIC_BASE_URL
        return OPENAI_BASE_URL if self.uses_cloud else self.generation_endpoint or self.base_url

    @classmethod
    def from_env(cls, config_path: Path = Path("pyproject.toml")) -> Settings:
        """Read project settings, with environment variables taking precedence."""
        try:
            with config_path.open("rb") as file:
                config = tomllib.load(file).get("tool", {}).get("interview-copilot", {})
        except FileNotFoundError:
            config = {}
        provider = _env_str("IC_GENERATION_PROVIDER", LM_STUDIO_PROVIDER)
        cloud = provider in CLOUD_PROVIDERS
        default_cloud_model = DEFAULT_ANTHROPIC_MODEL if provider == ANTHROPIC_PROVIDER else DEFAULT_OPENAI_MODEL
        local_model = _env_str("IC_LMSTUDIO_MODEL", config.get("model", "qwen/qwen3.8-27b"))
        return cls(
            base_url=_env_str("IC_LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1"),
            model=_env_str("IC_GENERATION_MODEL", default_cloud_model if cloud else local_model),
            api_key=_env_str("IC_LMSTUDIO_API_KEY", "lm-studio"),
            temperature=_env_float("IC_TEMPERATURE", float(config.get("temperature", 0.4))),
            max_tokens=(_env_int("IC_OPENAI_MAX_OUTPUT_TOKENS", 1024) if cloud
                        else _env_int("IC_MAX_TOKENS", int(config.get("max_tokens", 384)))),
            connect_timeout=_env_float("IC_TIMEOUT_CONNECT", 5.0),
            read_timeout=_env_float("IC_TIMEOUT_READ", 120.0),
            max_retries=_env_int("IC_MAX_RETRIES", 1),
            disable_thinking=_env_bool("IC_OPENAI_DISABLE_REASONING" if cloud else "IC_DISABLE_THINKING", True),
            backend=_env_str("IC_LMSTUDIO_BACKEND", "native"),
            embedding_model=_env_str("IC_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
            embedding_batch_size=_env_int("IC_EMBEDDING_BATCH_SIZE", DEFAULT_EMBEDDING_BATCH_SIZE),
            generation_provider=provider,
            openai_max_calls=_env_int("IC_OPENAI_MAX_CALLS", 10) if cloud else 10,
            generation_endpoint=_env_str("IC_GENERATION_BASE_URL", "") or None,
        )
