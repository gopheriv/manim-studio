"""Pooled synchronous HTTP transport backed by urllib3.PoolManager (zero new dependencies).

Provides connection pooling, keep-alive, bounded response streaming, TLS verification via certifi,
X-Request-ID propagation, and strict no-redirect / no-proxy pools for sensitive private-network calls.
When test suites monkeypatch ``urllib.request.urlopen``, requests transparently delegate to the
patched callable so existing unit tests remain compatible without modification.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

import certifi
import urllib3

from .observability.logging import current_request_id

_ORIG_URLOPEN = urllib.request.urlopen
_pool_lock = threading.Lock()
_default_pool: urllib3.PoolManager | None = None
_private_pool: urllib3.PoolManager | None = None


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    body: bytes
    headers: dict[str, str]


class HTTPTransportError(RuntimeError):
    """Network, TLS, timeout, or oversized response error from outbound HTTP."""


class HTTPStatusError(HTTPTransportError):
    """Non-2xx HTTP response carrying status code and bounded error body."""

    def __init__(self, status: int, body: bytes, message: str | None = None) -> None:
        self.status = status
        self.body = body
        super().__init__(message or f"HTTP {status}")


_REDIRECT_STRIP_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization", "api-key"})


def _get_pool(*, allow_redirects: bool = True) -> urllib3.PoolManager:
    global _default_pool, _private_pool
    with _pool_lock:
        if allow_redirects:
            if _default_pool is None:
                _default_pool = urllib3.PoolManager(
                    num_pools=16,
                    maxsize=16,
                    retries=urllib3.Retry(
                        total=None,
                        connect=0,
                        read=0,
                        status=0,
                        other=0,
                        redirect=5,
                        raise_on_redirect=True,
                        remove_headers_on_redirect=_REDIRECT_STRIP_HEADERS,
                    ),
                    cert_reqs="CERT_REQUIRED",
                    ca_certs=certifi.where(),
                )
            return _default_pool
        if _private_pool is None:
            _private_pool = urllib3.PoolManager(
                num_pools=8,
                maxsize=8,
                retries=False,
                cert_reqs="CERT_REQUIRED",
                ca_certs=certifi.where(),
            )
        return _private_pool


def close_pools() -> None:
    """Close pooled HTTP connections during graceful shutdown."""
    global _default_pool, _private_pool
    with _pool_lock:
        if _default_pool is not None:
            _default_pool.clear()
            _default_pool = None
        if _private_pool is not None:
            _private_pool.clear()
            _private_pool = None


def read_bounded(stream: Any, limit: int, *, error_message: str | None = None) -> bytes:
    """Read at most `limit` bytes from a file-like response stream, raising HTTPTransportError if exceeded."""
    try:
        raw = stream.read(limit + 1)
    except TypeError:
        raw = stream.read()
    if len(raw) > limit:
        raise HTTPTransportError(error_message or f"HTTP response exceeded {limit} bytes.")
    return raw


def _urlopen_is_patched(module_urlopen: Any | None = None) -> bool:
    if module_urlopen is not None and module_urlopen is not _ORIG_URLOPEN:
        return True
    return urllib.request.urlopen is not _ORIG_URLOPEN


def request_bytes(
    method: str,
    url: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_bytes: int = 16 * 1024 * 1024,
    allow_redirects: bool = True,
    propagate_request_id: bool = False,
    urlopen_override: Any | None = None,
) -> HTTPResponse:
    """Execute an HTTP request using urllib3 connection pooling with bounded body reading."""
    req_headers = dict(headers or {})
    if propagate_request_id and (req_id := current_request_id()):
        req_headers.setdefault("X-Request-ID", req_id)

    if _urlopen_is_patched(urlopen_override):
        opener = urlopen_override if (urlopen_override is not None and urlopen_override is not _ORIG_URLOPEN) else urllib.request.urlopen
        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        try:
            with opener(req, timeout=timeout) as response:
                raw = read_bounded(response, max_bytes)
                resp_headers = {str(k): str(v) for k, v in getattr(response, "headers", {}).items()}
                status_code = int(getattr(response, "status", 200) or 200)
                if status_code >= 300:
                    raise HTTPStatusError(status_code, raw, f"HTTP {status_code}")
                return HTTPResponse(status=status_code, body=raw, headers=resp_headers)
        except urllib.error.HTTPError as error:
            try:
                err_body = read_bounded(error, max_bytes)
            except HTTPTransportError:
                err_body = b""
            raise HTTPStatusError(error.code, err_body, f"HTTP {error.code}") from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise HTTPTransportError(str(error)) from error

    pool = _get_pool(allow_redirects=allow_redirects)
    try:
        response = pool.request(
            method,
            url,
            body=body,
            headers=req_headers,
            timeout=urllib3.Timeout(connect=min(timeout, 10.0), read=timeout),
            redirect=allow_redirects,
            preload_content=False,
        )
    except (urllib3.exceptions.HTTPError, TimeoutError, OSError) as error:
        raise HTTPTransportError(str(error)) from error

    finished = False
    try:
        chunks: list[bytes] = []
        total = 0
        for chunk in response.stream(64 * 1024):
            total += len(chunk)
            if total > max_bytes:
                raise HTTPTransportError(f"HTTP response exceeded {max_bytes} bytes.")
            chunks.append(chunk)
        finished = True
        raw = b"".join(chunks)
        resp_headers = {str(k): str(v) for k, v in response.headers.items()}
        if response.status >= 300:
            raise HTTPStatusError(response.status, raw, f"HTTP {response.status}")
        return HTTPResponse(status=response.status, body=raw, headers=resp_headers)
    except (urllib3.exceptions.HTTPError, TimeoutError, OSError) as error:
        raise HTTPTransportError(str(error)) from error
    finally:
        if not finished:
            response.close()
        response.release_conn()


def request_json(
    method: str,
    url: str,
    *,
    payload: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_bytes: int = 16 * 1024 * 1024,
    allow_redirects: bool = True,
    propagate_request_id: bool = False,
    urlopen_override: Any | None = None,
) -> Any:
    req_headers = {"Accept": "application/json", **(headers or {})}
    body: bytes | None = None
    if payload is not None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    response = request_bytes(
        method,
        url,
        body=body,
        headers=req_headers,
        timeout=timeout,
        max_bytes=max_bytes,
        allow_redirects=allow_redirects,
        propagate_request_id=propagate_request_id,
        urlopen_override=urlopen_override,
    )
    if not response.body:
        return {}
    return json.loads(response.body.decode("utf-8"))
