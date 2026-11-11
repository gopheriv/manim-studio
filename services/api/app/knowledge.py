from __future__ import annotations

import importlib.metadata
import json
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from .bundled_examples import examples_directory
from .embeddings import EmbeddingError, EmbeddingProvider, configured_embedding_provider
from .registry import COMPONENTS, COMPONENT_BY_ID
from .docs_loader import load_installed_api_records
from .upstream_docs import load_cached_upstream_docs
from .vector_store import QdrantVectorStore, VectorStoreError, configured_vector_store


_SEED_PATH = Path(__file__).with_name("knowledge_seed.json")
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[a-z0-9]+)*")
_LOGGER = logging.getLogger(__name__)
_STOP_WORDS = {"a", "an", "and", "as", "at", "by", "for", "from", "how", "in", "into", "it", "of", "on", "or", "show", "the", "then", "this", "to", "use", "with", "under", "its"}

_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "parabola": ("quadratic", "function", "plot", "axes"),
    "quadratic": ("parabola", "function", "formula"),
    "graph": ("plot", "function", "axes"),
    "plot": ("graph", "function", "axes"),
    "equation": ("formula", "mathtex", "latex"),
    "formula": ("equation", "mathtex", "latex"),
    "adding": ("shift", "translate", "move"),
    "add": ("shift", "translate", "move"),
    "changes": ("transform", "morph", "shift"),
    "change": ("transform", "morph", "shift"),
    "upward": ("shift", "raise", "translate"),
    "raise": ("shift", "upward", "translate"),
    "body": ("dot", "projectile", "trajectory"),
    "object": ("mobject", "dot", "shape"),
    "accelerating": ("acceleration", "accelerate", "projectile"),
    "accelerate": ("acceleration", "accelerating", "projectile"),
    "gravity": ("projectile", "trajectory", "kinematics", "acceleration"),
    "throw": ("projectile", "trajectory", "gravity"),
    "trajectory": ("path", "projectile", "move_along_path"),
    "oscillator": ("oscillation", "harmonic", "frequency"),
    "oscillate": ("oscillation", "harmonic", "frequency"),
    "spring": ("mass spring", "spring path", "stiffness", "spring constant", "oscillation", "harmonic"),
    "stiffness": ("spring", "spring constant", "hooke"),
    "mass": ("kilograms", "inertia", "spring", "force"),
    "frequency": ("oscillation", "harmonic", "period"),
    "amplitude": ("oscillation", "harmonic", "displacement"),
    "kinematics": ("velocity", "acceleration", "trajectory"),
    "velocity": ("kinematics", "motion", "trajectory"),
    "acceleration": ("kinematics", "velocity", "motion"),
    "force": ("acceleration", "motion", "newton"),
    "draw": ("create", "reveal"),
    "write": ("text", "formula", "reveal"),
    "move": ("shift", "translate", "motion"),
    "fade": ("fade_in", "fade_out", "opacity"),
    "highlight": ("indicate", "circumscribe", "surrounding_rectangle", "emphasis"),
    "message": ("text", "label", "write"),
}


@dataclass(frozen=True)
class KnowledgeRecord:
    id: str
    kind: str
    title: str
    text: str
    component_ids: tuple[str, ...]
    tags: tuple[str, ...]
    source_title: str
    source_url: str
    source_version: str
    retrieved_at: str | None
    supported_manim_versions: tuple[str, ...]

    def searchable_text(self) -> str:
        names = [COMPONENT_BY_ID[item]["name"] for item in self.component_ids]
        return " ".join((self.title, self.text, *self.tags, *self.component_ids, *names))


def _configured_semantic_adapters() -> tuple[EmbeddingProvider, QdrantVectorStore] | None:
    try:
        embedding_provider = configured_embedding_provider()
        vector_store = configured_vector_store()
    except (EmbeddingError, VectorStoreError) as error:
        _LOGGER.warning("Semantic retrieval configuration is invalid; using BM25 only: %s", error)
        return None
    if embedding_provider is None or vector_store is None:
        return None
    return embedding_provider, vector_store


def installed_manim_version() -> str | None:
    try:
        return importlib.metadata.version("manim")
    except importlib.metadata.PackageNotFoundError:
        return None


def _tokens(text: str) -> list[str]:
    tokens = _TOKEN_RE.findall(text.casefold().replace("_", " ").replace(".", " "))
    return [token for token in tokens if token not in _STOP_WORDS and len(token) > 1]


def _query_weights(query: str) -> dict[str, float]:
    weights: dict[str, float] = defaultdict(float)
    for token in _tokens(query):
        weights[token] += 1.0
        for related in _EXPANSIONS.get(token, ()):
            for expanded in _tokens(related):
                if expanded != token:
                    weights[expanded] += 0.32
    return dict(weights)


def _records_from_seed() -> list[KnowledgeRecord]:
    payload = json.loads(_SEED_PATH.read_text(encoding="utf-8"))
    if payload.get("schemaVersion") != "1.0.0" or not isinstance(payload.get("records"), list):
        raise ValueError(f"Knowledge seed at {_SEED_PATH} has an unsupported schema.")
    records: list[KnowledgeRecord] = []
    for raw in payload["records"]:
        source = raw["source"]
        ids = tuple(raw["componentIds"])
        unknown = sorted(set(ids) - set(COMPONENT_BY_ID))
        if unknown:
            raise ValueError(f"Knowledge record '{raw['id']}' refers to unknown component IDs: {unknown}")
        records.append(KnowledgeRecord(
            id=raw["id"], kind=raw["kind"], title=raw["title"], text=raw["text"],
            component_ids=ids, tags=tuple(raw.get("tags", [])), source_title=source["title"],
            source_url=source["url"], source_version=source["version"],
            retrieved_at=source.get("retrievedAt"),
            supported_manim_versions=tuple(raw.get("supportedManimVersions", [])),
        ))
    return records


def _installed_api_records() -> list[KnowledgeRecord]:
    return [KnowledgeRecord(**record) for record in load_installed_api_records(COMPONENTS)]


def _cached_upstream_api_records() -> list[KnowledgeRecord]:
    version = installed_manim_version() or "0.21.0"
    return [KnowledgeRecord(
        **{
            **record,
            "component_ids": tuple(record.get("component_ids", ())),
            "tags": tuple(record.get("tags", ())),
            "supported_manim_versions": tuple(record.get("supported_manim_versions", ())),
        }
    ) for record in load_cached_upstream_docs(version)]


def _registry_records() -> list[KnowledgeRecord]:
    version = installed_manim_version() or "0.21.0"
    records: list[KnowledgeRecord] = []
    for component in COMPONENTS:
        parameter_text = "; ".join(
            f"{name}: {definition['type']} (default {definition['default']})"
            for name, definition in component["parameters"].items()
        )
        input_text = "; ".join(f"{port['label']} ({port['type']})" for port in component["inputs"])
        output_text = "; ".join(f"{port['label']} ({port['type']})" for port in component["outputs"])
        documentation_text = "; ".join(component.get("documentationRefs", []))
        text = (f"{component['name']} is a {component['category']} component. {component['description']} "
                f"Parameters: {parameter_text or 'none'}. Inputs: {input_text or 'none'}. Outputs: {output_text or 'none'}. "
                f"Compiler operation: {component['kind']}. Documentation references: {documentation_text}.")
        records.append(KnowledgeRecord(
            id=f"registry:{component['id']}", kind="component", title=component["name"], text=text,
            component_ids=(component["id"],), tags=tuple(component["tags"]),
            source_title="Manim Studio component registry", source_url="repo://services/api/app/registry.py",
            source_version=component["version"], retrieved_at=None, supported_manim_versions=(version,),
        ))
    return records


def _example_records() -> list[KnowledgeRecord]:
    records: list[KnowledgeRecord] = []
    root = examples_directory()
    if root is None:
        return records
    runtime_version = installed_manim_version() or "0.21.0"
    for path in sorted(root.glob("*.json")):
        project = json.loads(path.read_text(encoding="utf-8"))
        component_ids = tuple(dict.fromkeys(node["componentId"] for node in project["graph"]["nodes"]))
        unknown = sorted(set(component_ids) - set(COMPONENT_BY_ID))
        if unknown:
            raise ValueError(f"Example '{path.name}' refers to unknown component IDs: {unknown}")
        component_names = [COMPONENT_BY_ID[item]["name"] for item in component_ids]
        event_text = "; ".join(
            f"{COMPONENT_BY_ID[next(node['componentId'] for node in project['graph']['nodes'] if node['id'] == event['nodeId'])]['name']} "
            f"starts at {event['start']} seconds for {event['duration']} seconds"
            for event in project["timeline"]
        )
        records.append(KnowledgeRecord(
            id=f"example:{path.stem}", kind="verified_example", title=project["name"],
            text=f"Verified {project['name']} example. Uses {', '.join(component_names)}. Timeline: {event_text}.",
            component_ids=component_ids, tags=tuple(component_id.split(".")[-1] for component_id in component_ids),
            source_title=f"Manim Studio example: {path.name}", source_url=f"repo://examples/{path.name}",
            source_version=project["schemaVersion"], retrieved_at=None, supported_manim_versions=(runtime_version,),
        ))
    return records


def _saved_component_records() -> list[KnowledgeRecord]:
    from .saved_components import list_components

    try:
        saved_components = list_components()
    except SQLAlchemyError as error:
        _LOGGER.warning("Saved components could not be loaded into retrieval: %s", error)
        return []

    version = installed_manim_version()
    records: list[KnowledgeRecord] = []
    for component in saved_components:
        component_ids = tuple(component.component_ids)
        unknown = sorted(set(component_ids) - set(COMPONENT_BY_ID))
        if unknown:
            _LOGGER.warning("Saved component %s references unavailable blocks %s; skipping retrieval record.", component.id, unknown)
            continue
        if not component_ids:
            continue
        node_descriptions = []
        for node in component.graph.nodes:
            definition = COMPONENT_BY_ID[node.component_id]
            label = f"{definition['name']} ({node.component_id})"
            if label not in node_descriptions:
                node_descriptions.append(label)
        events = f"{len(component.timeline)} scheduled animation or delay events"
        text = (
            f"User-saved reusable graph component {component.name}. {component.description} "
            f"Tags: {', '.join(component.tags) or 'none'}. Contains {len(component.graph.nodes)} nodes "
            f"and {len(component.graph.edges)} connections. Registered blocks: {'; '.join(node_descriptions)}. "
            f"Timeline: {events}."
        )
        records.append(KnowledgeRecord(
            id=f"saved-component:{component.id}", kind="user_component", title=component.name,
            text=text, component_ids=component_ids, tags=tuple(component.tags),
            source_title=f"User-saved Manim Studio component: {component.name}",
            source_url=f"repo://api/library/components/{component.id}",
            source_version=f"Manim Studio graph schema {component.schema_version}",
            retrieved_at=component.created_at.date().isoformat(),
            supported_manim_versions=(version,) if version else (),
        ))
    return records


class KnowledgeIndex:
    """Version-filtered hybrid retrieval over attributed docs, registry, and verified examples."""

    def __init__(self, records: list[KnowledgeRecord] | None = None) -> None:
        self.records = records if records is not None else (
            _records_from_seed() + _installed_api_records() + _cached_upstream_api_records()
            + _registry_records() + _example_records() + _saved_component_records()
        )
        self._doc_tokens = [_tokens(record.searchable_text()) for record in self.records]
        self._term_frequencies = [Counter(tokens) for tokens in self._doc_tokens]
        self._document_frequency: Counter[str] = Counter()
        for frequencies in self._term_frequencies:
            self._document_frequency.update(frequencies.keys())
        self._average_length = sum(map(len, self._doc_tokens)) / max(len(self._doc_tokens), 1)

    def reload(self) -> int:
        self.__init__()
        return len(self.records)

    @property
    def semantic_configured(self) -> bool:
        return _configured_semantic_adapters() is not None

    def sync_semantic_index(self) -> int:
        adapters = _configured_semantic_adapters()
        if adapters is None:
            return 0
        embedding_provider, vector_store = adapters
        records_to_update = vector_store.records_requiring_update(
            self.records, embedding_provider.model, embedding_provider.dimensions
        )
        if not records_to_update:
            return 0
        vectors = embedding_provider.embed([record.searchable_text() for record in records_to_update])
        if len(vectors) != len(records_to_update):
            raise EmbeddingError("Embedding provider returned an incomplete corpus batch.")
        return vector_store.upsert_records(
            records_to_update, vectors, embedding_provider.dimensions, embedding_provider.model
        )

    def search_components(self, query: str, limit: int = 8, *, category: str | None = None,
                          tags: list[str] | None = None, manim_version: str | None = None,
                          execution_behavior: str | None = None) -> list[dict[str, Any]]:
        query_weights = _query_weights(query)
        if not query_weights:
            return []
        requested_version = manim_version or installed_manim_version()
        lexical_scores: dict[str, tuple[float, KnowledgeRecord, list[str]]] = {}
        record_count = max(len(self.records), 1)
        k1, b = 1.5, 0.75
        for record, frequencies, tokens in zip(self.records, self._term_frequencies, self._doc_tokens, strict=True):
            if requested_version and record.supported_manim_versions and requested_version not in record.supported_manim_versions:
                continue
            document_length = len(tokens)
            score = 0.0
            for term, query_weight in query_weights.items():
                frequency = frequencies.get(term, 0)
                if frequency == 0:
                    continue
                df = self._document_frequency[term]
                inverse_document_frequency = math.log(1 + (record_count - df + 0.5) / (df + 0.5))
                denominator = frequency + k1 * (1 - b + b * document_length / max(self._average_length, 1))
                score += query_weight * inverse_document_frequency * frequency * (k1 + 1) / denominator
            if score > 0:
                present = set(tokens)
                matched = sorted(term for term in query_weights if term in present)
                lexical_scores[record.id] = (score, record, matched)

        ordered_lexical = sorted(lexical_scores.values(), key=lambda hit: (-hit[0], hit[1].id))
        lexical_ranks = {record.id: rank for rank, (_score, record, _matched) in enumerate(ordered_lexical, start=1)}
        dense_ranks: dict[str, int] = {}
        semantic_available = False
        adapters = _configured_semantic_adapters()
        if adapters is not None:
            embedding_provider, vector_store = adapters
            try:
                query_vector = embedding_provider.embed([query])[0]
                dense_points = vector_store.query(
                    query_vector, limit=min(max(limit * 8, 40), 200), model=embedding_provider.model
                )
                records_by_id = {record.id: record for record in self.records}
                for point in dense_points:
                    record_id = point.get("payload", {}).get("recordId")
                    record = records_by_id.get(record_id) if isinstance(record_id, str) else None
                    if record is None:
                        continue
                    if requested_version and record.supported_manim_versions and requested_version not in record.supported_manim_versions:
                        continue
                    if record.id not in dense_ranks:
                        dense_ranks[record.id] = len(dense_ranks) + 1
                semantic_available = True
            except (EmbeddingError, VectorStoreError, IndexError, TypeError, ValueError) as error:
                _LOGGER.warning("Semantic retrieval failed; using BM25 only: %s", error)

        if semantic_available:
            records_by_id = {record.id: record for record in self.records}
            record_hits = []
            # Weighted reciprocal-rank fusion keeps the two ranking scales comparable.
            for record_id in set(lexical_ranks) | set(dense_ranks):
                score = 0.55 / (60 + lexical_ranks[record_id]) if record_id in lexical_ranks else 0.0
                score += 0.45 / (60 + dense_ranks[record_id]) if record_id in dense_ranks else 0.0
                record = records_by_id[record_id]
                matched = lexical_scores.get(record_id, (0.0, record, []))[2]
                record_hits.append((score, record, matched))
        else:
            record_hits = ordered_lexical

        by_component: dict[str, list[tuple[float, KnowledgeRecord, list[str]]]] = defaultdict(list)
        for hit in record_hits:
            for component_id in hit[1].component_ids:
                by_component[component_id].append(hit)

        filtered_tags = {tag.casefold() for tag in tags or []}
        candidates: list[tuple[float, str, list[tuple[float, KnowledgeRecord, list[str]]]]] = []
        maximum_hit_score = max((hit[0] for hits in by_component.values() for hit in hits), default=1.0)
        for component_id, hits in by_component.items():
            component = COMPONENT_BY_ID[component_id]
            if category and component["category"].casefold() != category.casefold():
                continue
            if execution_behavior and component["executionBehavior"] != execution_behavior:
                continue
            if filtered_tags and not filtered_tags.intersection(tag.casefold() for tag in component["tags"]):
                continue
            ordered_hits = sorted(hits, key=lambda hit: (-hit[0], hit[1].id))
            # The strongest supporting chunk dominates; another independent hit adds confidence.
            raw_score = ordered_hits[0][0] + (0.18 * ordered_hits[1][0] if len(ordered_hits) > 1 else 0)
            component_terms = set(_tokens(" ".join((component_id, component["name"], component["description"], *component["tags"]))))
            metadata_overlap = sum(weight for term, weight in query_weights.items() if term in component_terms)
            raw_score += maximum_hit_score * 0.28 * min(metadata_overlap, 3.0)
            candidates.append((raw_score, component_id, ordered_hits[:3]))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        maximum = candidates[0][0] if candidates else 1.0
        results: list[dict[str, Any]] = []
        for raw_score, component_id, hits in candidates[:limit]:
            evidence = []
            for score, record, _matched in hits:
                evidence.append({
                    "recordId": record.id, "kind": record.kind, "title": record.title,
                    "sourceTitle": record.source_title, "sourceUrl": record.source_url,
                    "sourceVersion": record.source_version, "retrievedAt": record.retrieved_at,
                    "supportedManimVersions": list(record.supported_manim_versions),
                    "score": round(score / maximum, 4),
                    "excerpt": record.text[:280],
                })
            matched_terms = sorted({term for _score, _record, terms in hits for term in terms})
            results.append({
                "score": round(raw_score / maximum, 3), "component": COMPONENT_BY_ID[component_id],
                "matchedTerms": matched_terms, "evidence": evidence,
                "retrievalMode": "hybrid" if semantic_available else "bm25",
            })
        return results


knowledge_index = KnowledgeIndex()
