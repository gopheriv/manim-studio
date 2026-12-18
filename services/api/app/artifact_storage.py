from __future__ import annotations

import shutil
from pathlib import Path
from typing import BinaryIO, Protocol
from urllib.parse import unquote, urlsplit

from .config import get_settings


def _local_path_in_data_root(location: str) -> Path | None:
    try:
        path = Path(location).expanduser().resolve()
        from .storage import data_root

        root = data_root().resolve()
        return path if path.is_relative_to(root) else None
    except (OSError, RuntimeError, ValueError):
        return None


class ArtifactStore(Protocol):
    kind: str

    def persist_file(self, source: Path, key: str, content_type: str | None = None) -> str: ...
    def local_path(self, location: str) -> Path | None: ...
    def open(self, location: str) -> BinaryIO: ...
    def read_text(self, location: str) -> str: ...
    def read_tail(self, location: str, limit: int) -> tuple[int, bytes] | None: ...
    def delete(self, location: str) -> None: ...


def _local_tail(path: Path, limit: int) -> tuple[int, bytes]:
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        start = max(0, end - limit)
        stream.seek(start)
        return start, stream.read(end - start)


class LocalArtifactStore:
    """Filesystem adapter used by default for local development."""

    kind = "local"

    def persist_file(self, source: Path, key: str, content_type: str | None = None) -> str:
        if not source.is_file():
            raise FileNotFoundError(source)
        parts = self._safe_parts(key)
        from .storage import data_root

        root = data_root().resolve()
        destination = root.joinpath(*parts).resolve()
        if not destination.is_relative_to(root):
            raise ValueError("Artifact key must stay within the configured data directory.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.resolve() != destination:
            shutil.copy2(source, destination)
        return str(destination)

    @staticmethod
    def _safe_parts(key: str) -> tuple[str, ...]:
        normalized = key.replace("\\", "/").strip("/")
        parts = tuple(normalized.split("/"))
        if not normalized or any(part in {"", ".", ".."} for part in parts):
            raise ValueError("Artifact key must be a safe relative path.")
        return parts

    def local_path(self, location: str) -> Path | None:
        if location.startswith("s3://"):
            return None
        return _local_path_in_data_root(location)

    def open(self, location: str) -> BinaryIO:
        path = self.local_path(location)
        if path is None:
            raise ValueError("An S3 artifact cannot be opened by the local store.")
        return path.open("rb")

    def read_text(self, location: str) -> str:
        path = self.local_path(location)
        if path is None:
            raise ValueError("An S3 artifact cannot be read by the local store.")
        return path.read_text(encoding="utf-8", errors="replace")

    def read_tail(self, location: str, limit: int) -> tuple[int, bytes] | None:
        path = self.local_path(location)
        return _local_tail(path, limit) if path is not None else None

    def delete(self, location: str) -> None:
        path = self.local_path(location)
        if path is None:
            raise ValueError("An S3 artifact cannot be deleted by the local store.")
        path.unlink(missing_ok=True)


class S3ArtifactStore:
    """S3 and S3-compatible object storage adapter."""

    kind = "s3"

    def __init__(self, bucket: str, client: object, prefix: str = "") -> None:
        self.bucket = bucket
        self.client = client
        self.prefix = prefix.strip("/")
        if self.prefix and any(part in {"", ".", ".."} for part in self.prefix.split("/")):
            raise ValueError("S3 prefix must be a safe relative object key prefix.")

    def _key(self, key: str) -> str:
        normalized = key.replace("\\", "/").strip("/")
        if not normalized or any(part in {"", ".", ".."} for part in normalized.split("/")):
            raise ValueError("Artifact key must be a safe relative object key.")
        return f"{self.prefix}/{normalized}" if self.prefix else normalized

    def _location_parts(self, location: str) -> tuple[str, str]:
        parsed = urlsplit(location)
        if parsed.scheme != "s3" or not parsed.netloc or not parsed.path:
            raise ValueError("Artifact location is not a valid s3:// URI.")
        if parsed.netloc != self.bucket:
            raise ValueError("S3 artifact location is outside the configured bucket.")
        key = unquote(parsed.path.lstrip("/"))
        if self.prefix and not key.startswith(f"{self.prefix}/"):
            raise ValueError("S3 artifact location is outside the configured prefix.")
        return parsed.netloc, key

    def persist_file(self, source: Path, key: str, content_type: str | None = None) -> str:
        if not source.is_file():
            raise FileNotFoundError(source)
        object_key = self._key(key)
        metadata_type = content_type or ("video/mp4" if source.suffix.lower() == ".mp4" else None)
        extra_args = {"ContentType": metadata_type} if metadata_type else {}
        self.client.upload_file(str(source), self.bucket, object_key, ExtraArgs=extra_args)
        return f"s3://{self.bucket}/{object_key}"

    def local_path(self, location: str) -> Path | None:
        if location.startswith("s3://"):
            return None
        return _local_path_in_data_root(location)

    def open(self, location: str) -> BinaryIO:
        bucket, key = self._location_parts(location)
        response = self.client.get_object(Bucket=bucket, Key=key)
        return response["Body"]

    def read_text(self, location: str) -> str:
        body = self.open(location)
        try:
            return body.read().decode("utf-8", errors="replace")
        finally:
            body.close()

    def read_tail(self, location: str, limit: int) -> tuple[int, bytes] | None:
        path = self.local_path(location)
        if path is not None:
            return _local_tail(path, limit)
        bucket, key = self._location_parts(location)
        # A missing/rotating log must not break status updates. Never fetch an entire object as a fallback.
        try:
            response = self.client.get_object(Bucket=bucket, Key=key, Range=f"bytes=-{limit}")
            body = response["Body"]
            try:
                span = response.get("ContentRange", "")
                if span.startswith("bytes "):
                    start = int(span.removeprefix("bytes ").split("-", 1)[0])
                elif 0 <= response.get("ContentLength", -1) <= limit:
                    start = 0
                else:
                    return None
                return start, body.read(limit)
            finally:
                body.close()
        except Exception:
            return None

    def delete(self, location: str) -> None:
        bucket, key = self._location_parts(location)
        self.client.delete_object(Bucket=bucket, Key=key)


def create_artifact_store() -> ArtifactStore:
    cfg = get_settings().storage
    store_kind = cfg.backend
    if store_kind == "local":
        return LocalArtifactStore()
    if store_kind != "s3":
        raise ValueError("MANIM_STUDIO_ARTIFACT_STORE must be 'local' or 's3'.")

    bucket = cfg.s3_bucket
    if not bucket:
        raise ValueError("MANIM_STUDIO_S3_BUCKET is required when artifact storage is S3.")

    import boto3
    from botocore.config import Config

    client_options: dict[str, object] = {
        "service_name": "s3",
        "region_name": cfg.s3_region,
        "endpoint_url": cfg.s3_endpoint_url,
    }
    if cfg.s3_access_key_id:
        client_options["aws_access_key_id"] = cfg.s3_access_key_id
    if cfg.s3_secret_access_key:
        client_options["aws_secret_access_key"] = cfg.s3_secret_access_key
    if cfg.s3_session_token:
        client_options["aws_session_token"] = cfg.s3_session_token
    addressing_style = cfg.s3_addressing_style
    if addressing_style not in {"auto", "path", "virtual"}:
        raise ValueError("MANIM_STUDIO_S3_ADDRESSING_STYLE must be auto, path, or virtual.")
    client_options["config"] = Config(
        connect_timeout=10,
        read_timeout=30,
        retries={"max_attempts": 3, "mode": "standard"},
        s3={"addressing_style": addressing_style},
    )
    client = boto3.client(**client_options)
    return S3ArtifactStore(
        bucket=bucket,
        client=client,
        prefix=cfg.s3_prefix,
    )
