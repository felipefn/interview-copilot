"""Embedding provider interface and LM Studio implementation."""

from __future__ import annotations

from collections.abc import Sequence
from math import isfinite
from typing import Protocol

import httpx2

from ..config import Settings


class EmbeddingError(RuntimeError):
    """The provider could not produce valid embeddings."""


class EmbeddingUnavailableError(EmbeddingError):
    """The embedding service or configured model cannot be used right now."""


class EmbeddingProvider(Protocol):
    def embed_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """Embed documents with one vector per text, in input order."""
        ...

    def embed_query(self, text: str) -> Sequence[float]:
        """Embed a query in the same vector space as the documents."""
        ...


class LMStudioEmbeddingProvider:
    """Batch retrieval embeddings through the configured LM Studio server."""

    def __init__(self, settings: Settings, *, transport: httpx2.BaseTransport | None = None) -> None:
        batch_size = settings.embedding_batch_size
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("Embedding batch size must be a positive integer (IC_EMBEDDING_BATCH_SIZE).")
        self._batch_size = batch_size
        self._model = settings.embedding_model
        self._dimension: int | None = None
        base_url = settings.base_url.rstrip("/")
        if base_url.endswith("/api/v1"):
            base_url = base_url.removesuffix("/api/v1")
        else:
            base_url = base_url.removesuffix("/v1")
        self._http = httpx2.Client(
            base_url=f"{base_url}/v1/",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            timeout=httpx2.Timeout(
                connect=settings.connect_timeout, read=settings.read_timeout,
                write=settings.connect_timeout, pool=settings.connect_timeout,
            ),
            transport=transport if transport is not None else httpx2.HTTPTransport(retries=settings.max_retries),
        )

    def close(self) -> None:
        self._http.close()

    def embed_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return self._embed(texts, "search_document:")

    def embed_query(self, text: str) -> Sequence[float]:
        return self._embed((text,), "search_query:")[0]

    def _embed(self, texts: Sequence[str], prefix: str) -> list[list[float]]:
        embeddings: list[list[float]] = []
        dimension = self._dimension
        task_prefix = f"{prefix} " if "nomic-embed" in self._model.casefold() else ""
        for start in range(0, len(texts), self._batch_size):
            batch = [f"{task_prefix}{text}" for text in texts[start:start + self._batch_size]]
            ordered = self._request_batch(batch)
            for vector in ordered:
                if dimension is None:
                    dimension = len(vector)
                elif len(vector) != dimension:
                    raise EmbeddingError(f"Embedding dimension mismatch: expected {dimension}, got {len(vector)}.")
            embeddings.extend(ordered)
        self._dimension = dimension
        return embeddings

    def _request_batch(self, batch: list[str]) -> list[list[float]]:
        try:
            response = self._http.post("embeddings", json={"model": self._model, "input": batch})
            response.raise_for_status()
        except httpx2.HTTPStatusError as error:
            message = f"LM Studio embeddings returned HTTP {error.response.status_code} for model {self._model!r}"
            try:
                detail = error.response.json()["error"]
                if isinstance(detail, dict):
                    detail = detail.get("message")
                if isinstance(detail, str):
                    message += ": " + " ".join(detail.split())[:200]
            except (ValueError, KeyError, TypeError):
                pass
            status = error.response.status_code
            if status in {401, 403, 404, 408, 429} or status >= 500:
                raise EmbeddingUnavailableError(message) from error
            raise EmbeddingError(message) from error
        except httpx2.TimeoutException as error:
            raise EmbeddingUnavailableError("LM Studio embeddings request timed out.") from error
        except httpx2.TransportError as error:
            raise EmbeddingUnavailableError(f"LM Studio embeddings request failed: {error}") from error
        except (httpx2.RequestError, httpx2.InvalidURL) as error:
            raise EmbeddingError(f"LM Studio embeddings request failed: {error}") from error

        try:
            payload = response.json()
        except ValueError as error:
            raise EmbeddingError("LM Studio returned invalid JSON for embeddings.") from error
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or len(data) != len(batch):
            raise EmbeddingError(f"Expected {len(batch)} embeddings in the LM Studio response.")

        by_index: dict[int, list[float]] = {}
        for entry in data:
            index = entry.get("index") if isinstance(entry, dict) else None
            if type(index) is not int or not 0 <= index < len(batch) or index in by_index:
                raise EmbeddingError("LM Studio returned an invalid or duplicate embedding index.")
            values = entry.get("embedding")
            if not isinstance(values, list) or not values:
                raise EmbeddingError("LM Studio returned a missing or empty embedding vector.")
            if any(type(value) not in (int, float) for value in values):
                raise EmbeddingError("Embedding vectors must contain numeric values.")
            try:
                vector = [float(value) for value in values]
            except OverflowError as error:
                raise EmbeddingError("Embedding vectors must contain finite values.") from error
            if not all(map(isfinite, vector)):
                raise EmbeddingError("Embedding vectors must contain finite values.")
            if not any(vector):
                raise EmbeddingError("LM Studio returned a zero embedding vector.")
            by_index[index] = vector
        return [by_index[index] for index in range(len(batch))]
