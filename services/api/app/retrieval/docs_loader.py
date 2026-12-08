from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import inspect
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from ..registry import COMPONENTS

_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+")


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


def _resolve_symbol(module: ModuleType | Any, symbol: str) -> Any | None:
    target: Any = module
    for segment in symbol.split("."):
        target = getattr(target, segment, None)
        if target is None:
            return None
    return target


def _installed_version() -> str | None:
    try:
        return importlib.metadata.version("manim")
    except importlib.metadata.PackageNotFoundError:
        return None


def load_installed_api_records(
    components: list[dict[str, Any]] | None = None,
    *,
    manim_module: ModuleType | Any | None = None,
    version: str | None = None,
    retrieved_at: str | None = None,
) -> list[dict[str, Any]]:
    """Extract version-matched class and method docs from the installed ManimCE API.

    Importing Manim costs the API process hundreds of megabytes. An editor whose renders run on a private renderer
    (MANIM_STUDIO_RENDER_QUEUE=remote) never imports it: it reads the records from MANIM_STUDIO_API_DOCS_CACHE, which
    `python -m app.retrieval.docs_loader write-cache PATH` writes once at install time, or goes without them.
    """
    target_components = components if components is not None else COMPONENTS
    if manim_module is None:
        cache = os.environ.get("MANIM_STUDIO_API_DOCS_CACHE", "").strip()
        if cache:
            cached = _read_cache(Path(cache), version or _installed_version(), target_components)
            if cached is not None:
                return cached
        if os.environ.get("MANIM_STUDIO_RENDER_QUEUE", "").strip().lower() == "remote":
            return []
        try:
            manim_module = importlib.import_module("manim")
        except (ImportError, OSError, RuntimeError):
            # Documentation enrichment is optional; a broken local render stack
            # must not prevent the API from starting with its curated corpus.
            return []
    manim_version = version or _installed_version()
    if not manim_version:
        return []
    indexed_at = retrieved_at or datetime.now(UTC).date().isoformat()
    records: list[dict[str, Any]] = []
    for component in target_components:
        component_id = component["id"]
        for symbol in component.get("manimSymbols", []):
            target = _resolve_symbol(manim_module, symbol)
            if target is None:
                continue
            docstring = inspect.getdoc(target) or ""
            if not docstring.strip():
                continue
            try:
                signature = str(inspect.signature(target))
            except (TypeError, ValueError):
                signature = ""
            target_kind = "api_class" if inspect.isclass(target) else "api_method"
            module_name = getattr(target, "__module__", "manim")
            qualname = getattr(target, "__qualname__", symbol)
            canonical_symbol = f"{module_name}.{qualname}"
            tags = tuple(dict.fromkeys([*component.get("tags", []), *symbol.replace(".", " ").split()]))
            for chunk_index, chunk in enumerate(_semantic_chunks(docstring)):
                records.append({
                    "id": f"manim-api:{manim_version}:{component_id}:{symbol}:{chunk_index}",
                    "kind": target_kind,
                    "title": f"{symbol}{signature}",
                    "text": (
                        f"ManimCE {manim_version} API documentation for {symbol}. "
                        f"Studio component: {component['name']}. {component['description']} "
                        f"Compiler operation: {component['kind']}. {chunk}"
                    ),
                    "component_ids": (component_id,),
                    "tags": tags,
                    "source_title": f"ManimCE installed API ({manim_version}): {symbol}",
                    "source_url": f"package://manim/{canonical_symbol}",
                    "source_version": manim_version,
                    "retrieved_at": indexed_at,
                    "supported_manim_versions": (manim_version,),
                })
    return records


_TUPLE_FIELDS = ("component_ids", "tags", "supported_manim_versions")


def _components_fingerprint(components: list[dict[str, Any]]) -> str:
    summary = [[component["id"], component.get("manimSymbols", []), component["name"], component["description"],
                component["kind"], component.get("tags", [])] for component in components]
    return hashlib.sha256(json.dumps(summary, sort_keys=True).encode()).hexdigest()


def _read_cache(path: Path, version: str | None, components: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if (not version or payload.get("manimVersion") != version
                or payload.get("components") != _components_fingerprint(components)):
            return None
        return [{**record, **{field: tuple(record[field]) for field in _TUPLE_FIELDS}} for record in payload["records"]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def write_cache(path: Path) -> int:
    """Extract the installed Manim API docs once (this imports Manim) and save them for editors that must not."""
    version = _installed_version()
    if not version:
        raise RuntimeError("ManimCE is not installed.")
    records = load_installed_api_records(COMPONENTS, manim_module=importlib.import_module("manim"), version=version)
    payload = {"manimVersion": version, "components": _components_fingerprint(COMPONENTS), "records": records}
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, path)
    return len(records)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "write-cache":
        raise SystemExit("Usage: python -m app.retrieval.docs_loader write-cache PATH")
    print(f"Wrote {write_cache(Path(sys.argv[2]))} Manim API documentation records.")
