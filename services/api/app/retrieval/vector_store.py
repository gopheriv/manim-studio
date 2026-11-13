from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
from uuid import NAMESPACE_URL, uuid5


class VectorStoreError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class QdrantVectorStore:
    """Qdrant REST adapter. Only record IDs and attributed corpus metadata are stored."""

    def __init__(self, *, url: str | None = None, api_key: str | None = None,
                 collection: str | None = None, timeout: float = 10) -> None:
        self.url = (url if url is not None else os.environ.get("MANIM_STUDIO_QDRANT_URL", "")).strip().rstrip("/")
        self.api_key = (api_key if api_key is not None else os.environ.get("MANIM_STUDIO_QDRANT_API_KEY", "")).strip()
        self.collection = collection or os.environ.get("MANIM_STUDIO_QDRANT_COLLECTION", "manim_studio_knowledge")
        self.timeout = timeout
        if not self.url:
            raise VectorStoreError("Set MANIM_STUDIO_QDRANT_URL to enable semantic component search.")
        parsed_url = urllib.parse.urlsplit(self.url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise VectorStoreError("MANIM_STUDIO_QDRANT_URL must be an HTTP or HTTPS URL.")
        self._collection_path = f"/collections/{urllib.parse.quote(self.collection, safe='')}"

    @staticmethod
    def point_id(record_id: str) -> str:
        return str(uuid5(NAMESPACE_URL, f"manim-studio-knowledge:{record_id}"))

    @staticmethod
    def content_hash(record: Any, model: str, dimensions: int) -> str:
        contents = {
            "id": record.id,
            "kind": record.kind,
            "title": record.title,
            "text": record.searchable_text(),
            "componentIds": list(record.component_ids),
            "tags": list(record.tags),
            "sourceTitle": record.source_title,
            "sourceUrl": record.source_url,
            "sourceVersion": record.source_version,
            "retrievedAt": record.retrieved_at,
            "supportedManimVersions": list(record.supported_manim_versions),
            "embeddingModel": model,
            "embeddingDimensions": dimensions,
        }
        canonical = json.dumps(contents, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["api-key"] = self.api_key
        request = urllib.request.Request(
            f"{self.url}{path}",
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read().decode("utf-8")
            result = json.loads(payload) if payload else {}
            if not isinstance(result, dict):
                raise VectorStoreError("Qdrant returned a malformed response.")
            return result
        except urllib.error.HTTPError as error:
            raise VectorStoreError(f"Qdrant returned HTTP {error.code}.", status_code=error.code) from error
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise VectorStoreError(f"Could not reach Qdrant: {error}") from error

    def ensure_collection(self, dimensions: int) -> None:
        try:
            payload = self._request("GET", self._collection_path)
        except VectorStoreError as error:
            if error.status_code != 404:
                raise
            try:
                self._request("PUT", self._collection_path, {
                    "vectors": {"size": dimensions, "distance": "Cosine"},
                })
                return
            except VectorStoreError as create_error:
                # Another API replica may have created it between the GET and PUT.
                if create_error.status_code != 409:
                    raise
                payload = self._request("GET", self._collection_path)
        vectors = payload.get("result", {}).get("config", {}).get("params", {}).get("vectors", {})
        if isinstance(vectors, dict) and "size" in vectors:
            actual_dimensions = vectors["size"]
            if actual_dimensions != dimensions:
                raise VectorStoreError(
                    f"Qdrant collection '{self.collection}' has dimension {actual_dimensions}; "
                    f"configured embeddings use {dimensions}. Use a new collection or matching dimensions."
                )
        elif isinstance(vectors, dict):
            # Named vectors are not used by this adapter; refusing avoids writing to an ambiguous collection.
            raise VectorStoreError(f"Qdrant collection '{self.collection}' is configured with named vectors.")

    def records_requiring_update(self, records: list[Any], model: str, dimensions: int) -> list[Any]:
        self.ensure_collection(dimensions)
        changed: list[Any] = []
        for start in range(0, len(records), 64):
            batch = records[start:start + 64]
            payload = self._request("POST", f"{self._collection_path}/points", {
                "ids": [self.point_id(record.id) for record in batch],
                "with_payload": ["contentHash"],
                "with_vector": False,
            })
            points = payload.get("result", [])
            if not isinstance(points, list):
                raise VectorStoreError("Qdrant returned a malformed point retrieval response.")
            existing_hashes = {
                point.get("id"): point.get("payload", {}).get("contentHash")
                for point in points if isinstance(point, dict) and isinstance(point.get("payload"), dict)
            }
            for record in batch:
                point_id = self.point_id(record.id)
                if existing_hashes.get(point_id) != self.content_hash(record, model, dimensions):
                    changed.append(record)
        return changed

    def upsert_records(self, records: list[Any], vectors: list[list[float]], dimensions: int, model: str) -> int:
        if len(records) != len(vectors):
            raise VectorStoreError("The number of records and vectors must match.")
        self.ensure_collection(dimensions)
        total = 0
        for start in range(0, len(records), 64):
            points = []
            for record, vector in zip(records[start:start + 64], vectors[start:start + 64], strict=True):
                if len(vector) != dimensions:
                    raise VectorStoreError(f"Record '{record.id}' has an unexpected embedding dimension.")
                points.append({
                    "id": self.point_id(record.id),
                    "vector": vector,
                    "payload": {
                        "recordId": record.id,
                        "kind": record.kind,
                        "title": record.title,
                        "componentIds": list(record.component_ids),
                        "tags": list(record.tags),
                        "supportedManimVersions": list(record.supported_manim_versions),
                        "embeddingModel": model,
                        "contentHash": self.content_hash(record, model, dimensions),
                    },
                })
            self._request("PUT", f"{self._collection_path}/points?wait=true", {"points": points})
            total += len(points)
        return total

    def query(self, vector: list[float], limit: int = 100, model: str | None = None) -> list[dict[str, Any]]:
        request_body: dict[str, Any] = {
            "query": vector,
            "limit": limit,
            "with_payload": True,
            "with_vector": False,
        }
        if model:
            request_body["filter"] = {"must": [{"key": "embeddingModel", "match": {"value": model}}]}
        payload = self._request("POST", f"{self._collection_path}/points/query", request_body)
        points = payload.get("result", {}).get("points", [])
        if not isinstance(points, list):
            raise VectorStoreError("Qdrant returned a malformed query response.")
        return [point for point in points if isinstance(point, dict) and isinstance(point.get("payload"), dict)]


def configured_vector_store() -> QdrantVectorStore | None:
    if not os.environ.get("MANIM_STUDIO_QDRANT_URL", "").strip():
        return None
    return QdrantVectorStore()
