from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from typing import Protocol


class EmbeddingError(RuntimeError):
    pass


class EmbeddingProvider(Protocol):
    model: str
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one finite, fixed-width vector per input string."""


class OpenAIEmbeddingProvider:
    """Small synchronous adapter for OpenAI's embeddings endpoint."""

    def __init__(self, *, api_key: str | None = None, model: str | None = None,
                 dimensions: int | None = None, base_url: str | None = None) -> None:
        self.api_key = (api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")).strip()
        self.model = model if model is not None else os.environ.get("MANIM_STUDIO_EMBEDDING_MODEL", "text-embedding-3-small").strip()
        try:
            self.dimensions = dimensions if dimensions is not None else int(os.environ.get("MANIM_STUDIO_EMBEDDING_DIMENSIONS", "1536"))
        except ValueError as error:
            raise EmbeddingError("MANIM_STUDIO_EMBEDDING_DIMENSIONS must be a positive integer.") from error
        self.base_url = (base_url or os.environ.get(
            "MANIM_STUDIO_OPENAI_BASE_URL", "https://api.openai.com/v1"
        )).rstrip("/")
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
            request = urllib.request.Request(
                f"{self.base_url}/embeddings",
                data=json.dumps(request_body).encode("utf-8"),
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=45) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                raise EmbeddingError(f"Embedding provider returned HTTP {error.code}.") from error
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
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
    provider = os.environ.get("MANIM_STUDIO_EMBEDDING_PROVIDER", "openai").casefold()
    if provider in {"", "none", "disabled"} or not os.environ.get("OPENAI_API_KEY", "").strip():
        return None
    if provider != "openai":
        raise EmbeddingError(f"Unsupported embedding provider '{provider}'.")
    return OpenAIEmbeddingProvider()
