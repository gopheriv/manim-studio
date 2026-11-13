from __future__ import annotations

import hashlib
import html.parser
import http.client
import json
import logging
import os
import posixpath
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..registry import COMPONENT_BY_ID, COMPONENTS

_LOGGER = logging.getLogger(__name__)
_DOCS_HOST = "docs.manim.community"
_VERSION_RE = re.compile(r"^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:[A-Za-z0-9.+-]*)?$")
_INVENTORY_LINE_RE = re.compile(r"^(.+?)\s+(\S+:\S+)\s+-?\d+\s+(\S+)\s+(.+)$")
_MAX_INVENTORY_BYTES = 12 * 1024 * 1024
_MAX_INVENTORY_TEXT_BYTES = 64 * 1024 * 1024
_MAX_PAGE_BYTES = 2 * 1024 * 1024
_MAX_INDEXED_TEXT_CHARS = 32 * 1024 * 1024
_BLOCK_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "dt", "dd", "pre"}
_SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "header", "footer", "aside"}
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class InventoryObject:
    name: str
    role: str
    uri: str


@dataclass(frozen=True)
class UpstreamDocsLoadResult:
    version: str
    records: list[dict[str, Any]]
    pages_discovered: int
    pages_fetched: int
    pages_failed: int
    pages_skipped: int
    fetched_page_urls: tuple[str, ...] = ()
    failed_page_urls: tuple[str, ...] = ()
    skipped_page_urls: tuple[str, ...] = ()
    indexed_page_urls: tuple[str, ...] = ()


class UpstreamDocsError(RuntimeError):
    pass


def _docs_root(version: str) -> str:
    if not _VERSION_RE.fullmatch(version):
        raise UpstreamDocsError(f"Unsupported Manim documentation version: {version!r}")
    return f"https://{_DOCS_HOST}/en/v{version}/"


def _trusted_docs_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname == _DOCS_HOST
        and parsed.username is None
        and parsed.password is None
        and parsed.port in (None, 443)
    )


class _TrustedDocsRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request: Any, response: Any, code: int, message: str, headers: Any,
                         new_url: str) -> urllib.request.Request | None:
        if not _trusted_docs_url(new_url):
            raise UpstreamDocsError("The official documentation redirected outside its host.")
        return super().redirect_request(request, response, code, message, headers, new_url)


def _fetch_url(url: str, timeout: float, max_bytes: int) -> bytes:
    if not _trusted_docs_url(url):
        raise UpstreamDocsError("Refusing to fetch a URL outside the official Manim documentation host.")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; ManimStudio/0.1)", "Accept": "text/html, text/plain"},
    )
    try:
        opener = urllib.request.build_opener(_TrustedDocsRedirectHandler())
        with opener.open(request, timeout=timeout) as response:
            final_url = response.geturl()
            if not _trusted_docs_url(final_url):
                raise UpstreamDocsError("The official documentation redirected outside its host.")
            payload = response.read(max_bytes + 1)
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        raise UpstreamDocsError(f"Could not fetch official documentation: {error}") from error
    if len(payload) > max_bytes:
        raise UpstreamDocsError(f"Official documentation response exceeded the {max_bytes}-byte limit.")
    return payload


def parse_sphinx_inventory(payload: bytes, *, expected_version: str | None = None) -> list[InventoryObject]:
    """Parse the compressed version 2 inventory emitted by Sphinx."""
    if len(payload) > _MAX_INVENTORY_BYTES:
        raise UpstreamDocsError("The Sphinx inventory exceeded the response-size limit.")
    cursor = 0
    header_lines: list[bytes] = []
    for _ in range(4):
        newline = payload.find(b"\n", cursor)
        if newline < 0:
            raise UpstreamDocsError("The Sphinx inventory header is incomplete.")
        header_lines.append(payload[cursor:newline].rstrip(b"\r"))
        cursor = newline + 1
    if header_lines[0] != b"# Sphinx inventory version 2" or b"zlib" not in header_lines[3].lower():
        raise UpstreamDocsError("The official documentation did not provide a Sphinx version 2 inventory.")
    if not header_lines[1].lower().startswith(b"# project: manim"):
        raise UpstreamDocsError("The Sphinx inventory is not the Manim documentation project.")
    inventory_version = header_lines[2].removeprefix(b"# Version: ").decode("utf-8", errors="replace")
    if expected_version is not None and inventory_version and inventory_version != expected_version:
        raise UpstreamDocsError(
            f"Requested Manim docs version {expected_version}, but the inventory reports {inventory_version}."
        )

    decompressor = zlib.decompressobj()
    try:
        text = decompressor.decompress(payload[cursor:], _MAX_INVENTORY_TEXT_BYTES + 1)
        if len(text) > _MAX_INVENTORY_TEXT_BYTES or decompressor.unconsumed_tail:
            raise UpstreamDocsError("The Sphinx inventory exceeded the decompressed size limit.")
        text += decompressor.flush()
    except zlib.error as error:
        raise UpstreamDocsError("The Sphinx inventory payload is not valid zlib data.") from error
    if len(text) > _MAX_INVENTORY_TEXT_BYTES:
        raise UpstreamDocsError("The Sphinx inventory exceeded the decompressed size limit.")

    objects: list[InventoryObject] = []
    for line in text.decode("utf-8", errors="replace").splitlines():
        match = _INVENTORY_LINE_RE.match(line)
        if not match:
            continue
        name, role, uri, _display_name = match.groups()
        if not role.startswith("py:"):
            continue
        if uri.endswith("$"):
            uri = f"{uri[:-1]}{name}"
        parsed = urllib.parse.urlsplit(uri)
        if parsed.scheme or parsed.netloc or not parsed.path or parsed.path.startswith("/"):
            continue
        decoded_path = urllib.parse.unquote(parsed.path)
        if ".." in decoded_path.split("/") or posixpath.normpath(decoded_path).startswith("../"):
            continue
        objects.append(InventoryObject(name=name, role=role, uri=uri))
    return objects


class _SphinxPageParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_stack: list[str] = []
        self.main_depth = 0
        self.article_depth = 0
        self.blocks: list[tuple[str, str]] = []
        self.current_tag: str | None = None
        self.current_text: list[str] = []
        self.block_stack: list[str] = []
        self.title_parts: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.skip_stack:
            if tag not in _VOID_TAGS:
                self.skip_stack.append(tag)
            return
        if tag in _SKIP_TAGS:
            self.skip_stack.append(tag)
            return
        if tag == "main":
            self.main_depth += 1
        elif tag == "article":
            self.article_depth += 1
        elif tag == "title":
            self.in_title = True
        if tag in _BLOCK_TAGS and self.current_tag is None:
            self.current_tag = tag
            self.current_text = []
            self.block_stack = [tag]
        elif self.current_tag is not None and tag in _BLOCK_TAGS:
            self.block_stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.skip_stack:
            for index in range(len(self.skip_stack) - 1, -1, -1):
                if self.skip_stack[index] == tag:
                    del self.skip_stack[index:]
                    break
            return
        if tag == "title":
            self.in_title = False
        if self.current_tag is not None and tag in self.block_stack:
            self.block_stack.remove(tag)
            if not self.block_stack:
                value = " ".join(" ".join(self.current_text).split())
                if value:
                    self.blocks.append((self.current_tag, value))
                self.current_tag = None
                self.current_text = []
        if tag == "main" and self.main_depth:
            self.main_depth -= 1
        elif tag == "article" and self.article_depth:
            self.article_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.skip_stack:
            return
        if self.in_title:
            self.title_parts.append(data)
        if self.current_tag is not None:
            self.current_text.append(data)

    @property
    def title(self) -> str:
        return " ".join(" ".join(self.title_parts).split())


def _semantic_chunks(documentation: str, max_chars: int = 1400) -> list[str]:
    paragraphs = [" ".join(paragraph.split()) for paragraph in documentation.splitlines() if paragraph.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        sentences = _SENTENCE_BOUNDARY.split(paragraph)
        for sentence in sentences:
            while len(sentence) > max_chars:
                boundary = sentence.rfind(" ", 0, max_chars + 1)
                if boundary <= 0:
                    boundary = max_chars
                piece, sentence = sentence[:boundary].strip(), sentence[boundary:].strip()
                if current:
                    chunks.append(current)
                    current = ""
                if piece:
                    chunks.append(piece)
            if not sentence:
                continue
            candidate = f"{current} {sentence}".strip()
            if current and len(candidate) > max_chars:
                chunks.append(current)
                current = sentence
            else:
                current = candidate
    if current:
        chunks.append(current)
    return chunks


def _component_ids_by_page(objects: list[InventoryObject]) -> dict[str, tuple[str, ...]]:
    targets: list[tuple[str, str]] = []
    for component in COMPONENTS:
        for symbol in component.get("manimSymbols", []):
            targets.append((component["id"], symbol.casefold().lstrip("~")))
    by_page: dict[str, set[str]] = {}
    for item in objects:
        name = item.name.casefold().lstrip("~")
        page = item.uri.split("#", 1)[0]
        for component_id, symbol in targets:
            short_name = symbol.rsplit(".", 1)[-1]
            if name == symbol or name == short_name or name.endswith(f".{symbol}") or name.endswith(f".{short_name}"):
                by_page.setdefault(page, set()).add(component_id)
    return {page: tuple(sorted(ids)) for page, ids in by_page.items()}


def _page_records(page_url: str, page_path: str, version: str, component_ids: tuple[str, ...],
                  page_objects: list[InventoryObject], payload: bytes, retrieved_at: str,
                  max_text_chars: int) -> list[dict[str, Any]]:
    parser = _SphinxPageParser()
    try:
        parser.feed(payload.decode("utf-8", errors="replace"))
        parser.close()
    except (ValueError, AssertionError):
        return []
    headings: list[str] = []
    sections: list[str] = []
    for tag, text in parser.blocks:
        if tag == "h1":
            headings.append(text)
        elif tag.startswith("h"):
            headings.append(text)
            sections.append(f"{text}. ")
        else:
            prefix = f"{headings[-1]}. " if headings else ""
            sections.append(f"{prefix}{text}")
    page_title = headings[0] if headings else parser.title.split(" — ", 1)[0] or page_path.rsplit("/", 1)[-1]
    document = "\n".join(sections)
    if not document.strip():
        return []
    roles = {item.role.removeprefix("py:") for item in page_objects}
    page_kind = next((f"api_{role}" for role in ("class", "module", "function", "method", "attribute", "data") if role in roles), "api_reference")
    symbols = sorted({item.name for item in page_objects})
    symbol_summary = ", ".join(symbols[:24])
    if len(symbols) > 24:
        symbol_summary += f", and {len(symbols) - 24} more"
    source_title = f"ManimCE Reference Manual {version}: {page_title}"
    stable_page = hashlib.sha256(page_path.encode("utf-8")).hexdigest()[:20]
    records: list[dict[str, Any]] = []
    for chunk_index, chunk in enumerate(_semantic_chunks(document[:max_text_chars])):
        records.append({
            "id": f"manim-manual:{version}:{stable_page}:{chunk_index}",
            "kind": page_kind,
            "title": f"{page_title} (manual section {chunk_index + 1})",
            "text": f"ManimCE {version} official API reference. {page_title}. API symbols on this page: {symbol_summary}. {chunk}",
            "component_ids": component_ids,
            "tags": tuple(dict.fromkeys(["manim", "api", "reference", *page_title.casefold().replace("_", " ").split()])),
            "source_title": source_title,
            "source_url": page_url,
            "source_version": version,
            "retrieved_at": retrieved_at,
            "supported_manim_versions": (version,),
        })
    return records


def load_upstream_api_records(
    version: str,
    *,
    fetcher: Callable[[str, float, int], bytes] | None = None,
    max_pages: int = 800,
    timeout: float = 8.0,
    workers: int = 8,
    retrieved_at: str | None = None,
) -> UpstreamDocsLoadResult:
    """Fetch and parse the official versioned ManimCE Sphinx API manual.

    Only the official documentation host is requested. Individual HTML pages are
    fetched concurrently with response-size limits; one unavailable page does
    not discard the rest of the manual.
    """
    if not 1 <= max_pages <= 2000:
        raise ValueError("max_pages must be between 1 and 2000.")
    root = _docs_root(version)
    fetch = fetcher or _fetch_url
    inventory_url = urllib.parse.urljoin(root, "objects.inv")
    inventory_payload = fetch(inventory_url, timeout, _MAX_INVENTORY_BYTES)
    if len(inventory_payload) > _MAX_INVENTORY_BYTES:
        raise UpstreamDocsError("The Sphinx inventory exceeded the response-size limit.")
    objects = parse_sphinx_inventory(inventory_payload, expected_version=version)
    if not objects:
        raise UpstreamDocsError("The official Sphinx inventory did not contain Python API entries.")

    page_objects: dict[str, list[InventoryObject]] = {}
    for item in objects:
        page = item.uri.split("#", 1)[0]
        if page.endswith(".html"):
            page_objects.setdefault(page, []).append(item)
    pages = sorted(page_objects)
    selected_pages = pages[:max_pages]
    indexed_at = retrieved_at or datetime.now(UTC).date().isoformat()
    component_ids_by_page = _component_ids_by_page(objects)
    records: list[dict[str, Any]] = []
    failed_pages: list[str] = []
    fetched_pages: list[str] = []
    indexed_pages: list[str] = []
    content_skipped_pages: list[str] = []
    remaining_text_chars = _MAX_INDEXED_TEXT_CHARS
    worker_count = max(1, min(workers, 16))
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        for offset in range(0, len(selected_pages), worker_count):
            batch_pages = selected_pages[offset:offset + worker_count]
            if remaining_text_chars <= 0:
                content_skipped_pages.extend(batch_pages)
                continue
            futures = {
                executor.submit(fetch, urllib.parse.urljoin(root, page), timeout, _MAX_PAGE_BYTES): page
                for page in batch_pages
            }
            batch_payloads: dict[str, bytes] = {}
            for future in as_completed(futures):
                page = futures[future]
                try:
                    payload = future.result()
                    if len(payload) > _MAX_PAGE_BYTES:
                        raise UpstreamDocsError("Reference page exceeded the response-size limit.")
                    batch_payloads[page] = payload
                except Exception as error:
                    _LOGGER.warning("Skipping Manim reference page %s: %s", page, error)
                    failed_pages.append(page)
            fetched_pages.extend(page for page in batch_pages if page in batch_payloads)
            for batch_index, page in enumerate(batch_pages):
                if remaining_text_chars <= 0:
                    content_skipped_pages.extend(batch_pages[batch_index:])
                    break
                payload = batch_payloads.get(page)
                if payload is None:
                    continue
                page_url = urllib.parse.urljoin(root, page)
                page_records = _page_records(
                    page_url, page, version, component_ids_by_page.get(page, ()), page_objects[page], payload,
                    indexed_at, remaining_text_chars,
                )
                if not page_records:
                    _LOGGER.warning("No structured API text could be extracted from Manim reference page %s", page)
                    failed_pages.append(page)
                    continue
                indexed_pages.append(page)
                records.extend(page_records)
                remaining_text_chars -= sum(len(record["text"]) for record in page_records)
            if remaining_text_chars <= 0:
                content_skipped_pages.extend(selected_pages[offset + worker_count:])
                break

    return UpstreamDocsLoadResult(
        version=version,
        records=records,
        pages_discovered=len(pages),
        pages_fetched=len(fetched_pages),
        pages_failed=len(failed_pages),
        pages_skipped=max(0, len(pages) - len(selected_pages)) + len(content_skipped_pages),
        fetched_page_urls=tuple(urllib.parse.urljoin(root, page) for page in sorted(fetched_pages)),
        failed_page_urls=tuple(urllib.parse.urljoin(root, page) for page in sorted(failed_pages)),
        skipped_page_urls=tuple(urllib.parse.urljoin(root, page) for page in (*pages[max_pages:], *content_skipped_pages)),
        indexed_page_urls=tuple(urllib.parse.urljoin(root, page) for page in sorted(indexed_pages)),
    )


def _data_root() -> Path:
    configured = os.environ.get("MANIM_STUDIO_DATA_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    project_root = next(
        (parent for parent in Path(__file__).resolve().parents if (parent / "examples").is_dir()),
        Path(__file__).resolve().parents[3],
    )
    return project_root / "data"


def _cache_path(version: str) -> Path:
    if not _VERSION_RE.fullmatch(version):
        raise ValueError("Invalid Manim documentation version for cache path.")
    return _data_root() / "upstream_docs" / f"manim-{version}.json"


def save_upstream_docs_cache(result: UpstreamDocsLoadResult) -> Path:
    path = _cache_path(result.version)
    path.parent.mkdir(parents=True, exist_ok=True)
    refreshed_pages = set(result.indexed_page_urls)
    merged_records = {
        record["id"]: record
        for record in load_cached_upstream_docs(result.version)
        if record.get("source_url") not in refreshed_pages
    }
    for record in result.records:
        merged_records[record["id"]] = record
    payload = {
        "schemaVersion": "1.0.0",
        "version": result.version,
        "retrievedAt": datetime.now(UTC).date().isoformat(),
        "pagesDiscovered": result.pages_discovered,
        "pagesFetched": result.pages_fetched,
        "pagesFailed": result.pages_failed,
        "pagesSkipped": result.pages_skipped,
        "records": [merged_records[record_id] for record_id in sorted(merged_records)],
    }
    temp_path = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temp_path, path)
    return path


def load_cached_upstream_docs(version: str) -> list[dict[str, Any]]:
    path = _cache_path(version)
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schemaVersion") != "1.0.0" or payload.get("version") != version:
            raise ValueError("cache schema or version mismatch")
        records = payload.get("records")
        if not isinstance(records, list) or len(records) > 100_000:
            raise ValueError("invalid records list")
        known_ids = set(COMPONENT_BY_ID)
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("text"), str):
                raise ValueError("invalid record")
            if not _trusted_docs_url(str(record.get("source_url", ""))):
                raise ValueError("untrusted source URL")
            if set(record.get("component_ids", ())) - known_ids:
                raise ValueError("unknown component ID")
        return records
    except (OSError, json.JSONDecodeError, AttributeError, TypeError, ValueError) as error:
        _LOGGER.warning("Ignoring invalid cached Manim docs at %s: %s", path, error)
        return []


def load_cached_upstream_docs_summary(version: str) -> dict[str, Any] | None:
    path = _cache_path(version)
    records = load_cached_upstream_docs(version)
    if not records:
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        summary = {
            "version": version,
            "pages_discovered": payload.get("pagesDiscovered", 0),
            "pages_fetched": payload.get("pagesFetched", 0),
            "pages_failed": payload.get("pagesFailed", 0),
            "pages_skipped": payload.get("pagesSkipped", 0),
        }
        if any(not isinstance(value, int) or value < 0 for key, value in summary.items() if key != "version"):
            raise ValueError("invalid cached ingestion counts")
        return summary
    except (OSError, json.JSONDecodeError, AttributeError, TypeError, ValueError) as error:
        _LOGGER.warning("Ignoring invalid Manim docs cache summary at %s: %s", path, error)
        return None
