"""Normalize local search terms and recognize registered domain names."""
from __future__ import annotations

import json
import re
import threading
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import snowballstemmer

from ..registry import COMPONENT_BY_ID

_TOKEN_RE = re.compile(r"[a-zа-яё0-9]+")
_CYRILLIC_RE = re.compile(r"[а-яё]")
_QUALIFIED_ID = re.compile(r"(?<![\w.])([a-z][a-z0-9_]*)\.[a-z][a-z0-9_]*(?!\w|\.\w)")
_REGISTRY_NAMESPACES = {component_id.split(".", 1)[0] for component_id in COMPONENT_BY_ID}
_STOP_WORDS = {
    "a", "an", "and", "as", "at", "by", "for", "from", "how", "in", "into", "it", "of", "on", "or", "show", "the", "then", "this", "to", "use", "with", "under", "its",
    "в", "на", "и", "с", "по", "за", "при", "около", "из", "для", "от", "до", "или", "как", "под", "у", "к", "о", "об", "над", "со", "во",
}
_STEMMERS = threading.local()


@lru_cache(maxsize=4096)
def _russian_stem(word: str) -> str:
    # Snowball's stemmer instance keeps per-call state.
    if not hasattr(_STEMMERS, "russian"):
        _STEMMERS.russian = snowballstemmer.stemmer("russian")
    return _STEMMERS.russian.stemWord(word.replace("ё", "е"))


def tokens(text: str) -> list[str]:
    words = _TOKEN_RE.findall(unicodedata.normalize("NFC", text.casefold()))
    return [_russian_stem(word) if _CYRILLIC_RE.search(word) else word
            for word in words if len(word) > 1 and word not in _STOP_WORDS]


def unknown_registry_id(query: str) -> bool:
    match = _QUALIFIED_ID.fullmatch(query)
    return bool(match and match[1] in _REGISTRY_NAMESPACES and query not in COMPONENT_BY_ID)


def mentioned_registry_ids(query: str) -> set[str]:
    """Recognize fully qualified block IDs embedded in a scene request."""
    return {match[0] for match in _QUALIFIED_ID.finditer(query.casefold()) if match[0] in COMPONENT_BY_ID}


def _load_aliases() -> dict[str, list[tuple[tuple[str, ...], str, str]]]:
    path = Path(__file__).with_name("knowledge_aliases_ru.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload["schemaVersion"] != "1.0.0" or set(payload["aliases"]) - COMPONENT_BY_ID.keys():
        raise ValueError("Russian retrieval aliases must reference the versioned registry.")
    aliases = defaultdict(list)
    for component_id, phrases in payload["aliases"].items():
        for phrase in phrases:
            words = tuple(tokens(phrase))
            if not words or not _CYRILLIC_RE.search(phrase.casefold()):
                raise ValueError(f"Invalid Russian alias for {component_id}.")
            aliases[words[0]].append((words, component_id, phrase))
    return dict(aliases)


_ALIASES = _load_aliases()
_ALIAS_WINDOW = 8
_NOTATION = (
    (re.compile(r"(?<!\w)[yу]\s*=\s*(?:[+−-]?\d*\s*[*·]?\s*[xх](?![a-zа-я])|(?:sin|cos|exp|log|sqrt|abs)\s*\(\s*[xх])"), "geometry.function_graph"),
    (re.compile(r"∫|\\int\b"), "plot.integral_area"),
    (re.compile(r"(?:∫|\\int\b)[^\n;]{0,80}\bd\s*x\b"), "geometry.function_graph"),
    (re.compile(r"\bf\s*=\s*m\s*[*·⋅]?\s*a\b"), "physics.force_to_acceleration"),
    (re.compile(r"\ba\s*[*·⋅]?\s*v\s*=\s*λ\s*[*·⋅]?\s*v\b"), "algebra.eigenvector_diagram"),
    (re.compile(r"\bz\s*=\s*f\s*\(\s*x\s*,\s*y\s*\)"), "three_d.height_surface"),
)


@dataclass(frozen=True)
class RegistryMatch:
    term: str
    strength: float
    exact: bool = False


def registry_matches(query: str, terms: list[str]) -> dict[str, RegistryMatch]:
    matches: dict[str, RegistryMatch] = {}
    covered: set[int] = set()
    position = 0
    while position < len(terms):
        candidates = [(words, component_id, phrase) for words, component_id, phrase in _ALIASES.get(terms[position], ())
                      if tuple(terms[position:position + len(words)]) == words]
        span = max((len(words) for words, _, _ in candidates), default=1)
        if span > 1:
            covered.update(range(position, position + span))
        for words, component_id, phrase in candidates:
            if len(words) != span:
                continue
            strength = 1.55 + .22 * min(span - 1, 4)
            if component_id == "animation.create" and span == 1:
                strength *= .45
            if component_id not in matches or matches[component_id].strength < strength:
                matches[component_id] = RegistryMatch(phrase, strength, span == len(terms))
        position += span
    for pattern, component_id in _NOTATION:
        match = pattern.search(query.casefold())
        if match and component_id not in matches:
            matches[component_id] = RegistryMatch(match[0], 1.55)
    if _CYRILLIC_RE.search(query.casefold()):
        # Russian allows reordered modifiers and intervening words. Require
        # every term within one local window and rank it below a contiguous
        # match of the same phrase length.
        windows = [{terms[index] for index in range(start, min(start + _ALIAS_WINDOW, len(terms))) if index not in covered}
                   for start in range(len(terms))]
        for term in dict.fromkeys(terms):
            for words, component_id, phrase in _ALIASES.get(term, ()):
                if len(words) < 2 or component_id in matches:
                    continue
                required = set(words)
                if any(required <= window for window in windows):
                    matches[component_id] = RegistryMatch(phrase, 1.43 + .22 * min(len(words) - 1, 4))
    return matches
