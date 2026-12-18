"""OpenAI embedding provider using pooled HTTP transport and centralized settings."""
from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from typing import Protocol

from .. import http_client
from ..config import get_settings


class EmbeddingError(RuntimeError):
    pass


class EmbeddingProvider(Protocol):
    model: str
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one finite, fixed-width vector per input string."""


class OpenAIEmbeddingProvider:
    """Small synchronous adapter for OpenAI's embeddings endpoint."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        base_url: str | None = None,
    ) -> None:
        settings = get_settings()
        self.api_key = (api_key if api_key is not None else settings.ai.openai_api_key).strip()
        self.model = model if model is not None else settings.retrieval.embedding_model
        try:
            self.dimensions = (
                dimensions if dimensions is not None else int(settings.retrieval.embedding_dimensions_raw)
            )
        except ValueError as error:
            raise EmbeddingError("MANIM_STUDIO_EMBEDDING_DIMENSIONS must be a positive integer.") from error
        self.base_url = (base_url or settings.ai.openai_base_url).rstrip("/")
        if not self.api_key:
            raise EmbeddingError("Set OPENAI_API_KEY to enable semantic component search.")
        if not self.model or self.dimensions < 1:
            raise EmbeddingError("The embedding model and dimensions must be configured.")

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float] | None] = [None] * len(texts)
        # Keep requests small and preserve original ordering via the response index.
        for start in range(0, len(texts), 64):
            batch = texts[start:start + 64]
            request_body = {
                "model": self.model,
                "input": batch,
                "dimensions": self.dimensions,
                "encoding_format": "float",
            }
            try:
                payload = http_client.request_json(
                    "POST",
                    f"{self.base_url}/embeddings",
                    payload=request_body,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=45,
                    urlopen_override=urllib.request.urlopen,
                )
            except http_client.HTTPStatusError as error:
                raise EmbeddingError(f"Embedding provider returned HTTP {error.status}.") from error
            except (http_client.HTTPTransportError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
                raise EmbeddingError(f"Could not get embeddings from the configured provider: {error}") from error

            if not isinstance(payload, dict):
                raise EmbeddingError("Embedding provider returned a malformed response.")
            data = payload.get("data")
            if not isinstance(data, list) or len(data) != len(batch):
                raise EmbeddingError("Embedding provider returned an incomplete vector batch.")
            for item in data:
                index = item.get("index")
                vector = item.get("embedding")
                if not isinstance(index, int) or index < 0 or index >= len(batch):
                    raise EmbeddingError("Embedding provider returned an invalid vector index.")
                if not isinstance(vector, list) or len(vector) != self.dimensions:
                    raise EmbeddingError("Embedding provider returned a vector with an unexpected dimension.")
                try:
                    parsed = [float(value) for value in vector]
                except (TypeError, ValueError) as error:
                    raise EmbeddingError("Embedding provider returned a non-numeric vector.") from error
                if not all(math.isfinite(value) for value in parsed):
                    raise EmbeddingError("Embedding provider returned a non-finite vector value.")
                absolute_index = start + index
                if vectors[absolute_index] is not None:
                    raise EmbeddingError("Embedding provider returned a duplicate vector index.")
                vectors[absolute_index] = parsed
        if any(vector is None for vector in vectors):
            raise EmbeddingError("Embedding provider omitted one or more input vectors.")
        return [vector for vector in vectors if vector is not None]


def configured_embedding_provider() -> EmbeddingProvider | None:
    settings = get_settings()
    provider = settings.retrieval.embedding_provider
    if provider in {"", "none", "disabled"} or not settings.ai.openai_api_key:
        return None
    if provider != "openai":
        raise EmbeddingError(f"Unsupported embedding provider '{provider}'.")
    return OpenAIEmbeddingProvider()
