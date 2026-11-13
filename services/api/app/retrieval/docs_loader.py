from __future__ import annotations

import importlib
import importlib.metadata
import inspect
import re
from datetime import datetime, timezone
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
    """Extract version-matched class and method docs from the installed ManimCE API."""
    target_components = components if components is not None else COMPONENTS
    if manim_module is None:
        try:
            manim_module = importlib.import_module("manim")
        except (ImportError, OSError, RuntimeError):
            # Documentation enrichment is optional; a broken local render stack
            # must not prevent the API from starting with its curated corpus.
            return []
    manim_version = version or _installed_version()
    if not manim_version:
        return []
    indexed_at = retrieved_at or datetime.now(timezone.utc).date().isoformat()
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
