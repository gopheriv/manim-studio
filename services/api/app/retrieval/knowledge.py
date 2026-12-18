from __future__ import annotations

import importlib.metadata
import json
import logging
import math
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from ..bundled_examples import examples_directory
from ..registry import COMPONENT_BY_ID, COMPONENTS
from .dependencies import component_dependencies, supports_manim
from .docs_loader import load_installed_api_records
from .embeddings import EmbeddingError, EmbeddingProvider, configured_embedding_provider
from .search_terms import mentioned_registry_ids, registry_matches, unknown_registry_id
from .search_terms import tokens as _tokens
from .upstream_docs import load_cached_upstream_docs
from .vector_store import QdrantVectorStore, VectorStoreError, configured_vector_store

_SEED_PATH = Path(__file__).with_name("knowledge_seed.json")
_LOGGER = logging.getLogger(__name__)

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
    diagnostic_codes: tuple[str, ...] = ()

    def searchable_text(self) -> str:
        names = [COMPONENT_BY_ID[item]["name"] for item in self.component_ids]
        return " ".join((self.title, self.text, *self.tags, *self.component_ids, *names))


def _configured_semantic_adapters() -> tuple[EmbeddingProvider, QdrantVectorStore] | None:
    from ..account_context import hosted_mode

    if hosted_mode():
        return None  # Semantic queries would otherwise send unmetered paid embedding requests.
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


def _query_weights(query_tokens: list[str]) -> dict[str, float]:
    weights: dict[str, float] = defaultdict(float)
    for token in query_tokens:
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
            diagnostic_codes=tuple(raw.get("diagnosticCodes", [])),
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


def _registry_record(component: dict[str, Any]) -> KnowledgeRecord:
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
    return KnowledgeRecord(
        id=f"registry:{component['id']}", kind="component", title=component["name"], text=text,
        component_ids=(component["id"],), tags=tuple(component["tags"]),
        source_title="Manim Studio component registry", source_url="repo://services/api/app/registry.py",
        source_version=component["version"], retrieved_at=None,
        supported_manim_versions=tuple(component["supportedManimVersions"]),
    )


def _registry_records() -> list[KnowledgeRecord]:
    return [_registry_record(component) for component in COMPONENTS]


def _evidence(record: KnowledgeRecord, score: float) -> dict[str, Any]:
    return {
        "recordId": record.id, "kind": record.kind, "title": record.title,
        "sourceTitle": record.source_title, "sourceUrl": record.source_url,
        "sourceVersion": record.source_version, "retrievedAt": record.retrieved_at,
        "supportedManimVersions": list(record.supported_manim_versions), "score": score,
        "excerpt": record.text[:280],
    }


def evidence_package(matches: list[dict[str, Any]], limit: int = 24) -> list[dict[str, Any]]:
    # Give every selected component its first citation before taking additional
    # evidence. Record IDs stay unique for the proposal's provenance budget.
    records: dict[str, dict[str, Any]] = {}
    for depth in range(max((len(match["evidence"]) for match in matches), default=0)):
        for match in matches:
            if depth < len(match["evidence"]):
                evidence = match["evidence"][depth]
                records.setdefault(evidence["recordId"], evidence)
                if len(records) == limit:
                    return list(records.values())
    return list(records.values())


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
    from ..account_context import hosted_mode
    from ..saved_components import list_components

    if hosted_mode():
        # The shared lexical and vector index may only contain public inputs.
        return []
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


@dataclass(frozen=True)
class _IndexSnapshot:
    records: list[KnowledgeRecord]
    doc_tokens: list[list[str]]
    term_frequencies: list[Counter[str]]
    document_frequency: Counter[str]
    average_length: float
    component_terms: dict[str, set[str]]

    @classmethod
    def build(cls, records: list[KnowledgeRecord] | None = None) -> _IndexSnapshot:
        loaded = records if records is not None else (
            _records_from_seed() + _installed_api_records() + _cached_upstream_api_records()
            + _registry_records() + _example_records() + _saved_component_records()
        )
        doc_tokens = [_tokens(record.searchable_text()) for record in loaded]
        term_frequencies = [Counter(tokens) for tokens in doc_tokens]
        document_frequency: Counter[str] = Counter()
        for frequencies in term_frequencies:
            document_frequency.update(frequencies.keys())
        average_length = sum(map(len, doc_tokens)) / max(len(doc_tokens), 1)
        component_terms = {
            item["id"]: set(_tokens(" ".join((item["id"], item["name"], item["description"], *item["tags"]))))
            for item in COMPONENTS
        }
        return cls(
            records=loaded,
            doc_tokens=doc_tokens,
            term_frequencies=term_frequencies,
            document_frequency=document_frequency,
            average_length=average_length,
            component_terms=component_terms,
        )


class KnowledgeIndex:
    """Version-filtered hybrid retrieval over attributed docs, registry, and verified examples.

    Supports lazy initialization (avoiding eager Manim import and DB reads during module import)
    and thread-safe atomic snapshot swaps on reload().
    """

    def __init__(self, records: list[KnowledgeRecord] | None = None, *, lazy: bool = False) -> None:
        self._lock = threading.RLock()
        self._snapshot: _IndexSnapshot | None = None if (lazy and records is None) else _IndexSnapshot.build(records)

    def _ensure_snapshot(self) -> _IndexSnapshot:
        snapshot = self._snapshot
        if snapshot is not None:
            return snapshot
        with self._lock:
            if self._snapshot is None:
                self._snapshot = _IndexSnapshot.build()
            return self._snapshot

    @property
    def records(self) -> list[KnowledgeRecord]:
        return self._ensure_snapshot().records

    def reload(self) -> int:
        # Build outside the write swap window, then atomically replace under lock to prevent torn reads.
        fresh = _IndexSnapshot.build()
        with self._lock:
            self._snapshot = fresh
            return len(fresh.records)

    @property
    def semantic_configured(self) -> bool:
        return _configured_semantic_adapters() is not None

    def sync_semantic_index(self) -> int:
        adapters = _configured_semantic_adapters()
        if adapters is None:
            return 0
        snapshot = self._ensure_snapshot()
        embedding_provider, vector_store = adapters
        records_to_update = vector_store.records_requiring_update(
            snapshot.records, embedding_provider.model, embedding_provider.dimensions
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
                          execution_behavior: str | None = None,
                          include_dependencies: bool = False) -> list[dict[str, Any]]:
        snapshot = self._ensure_snapshot()
        exact_query = query.strip().casefold()
        if unknown_registry_id(exact_query):
            return []
        query_tokens = _tokens(query)
        query_weights = _query_weights(query_tokens)
        aliases = registry_matches(query, query_tokens)
        requested_version = manim_version or installed_manim_version()
        exact_ids = {item["id"] for item in COMPONENTS
                     if exact_query in (item["id"].casefold(), item["name"].casefold())}
        exact_ids.update(mentioned_registry_ids(query))
        exact_ids.update(component_id for component_id, match in aliases.items() if match.exact)
        if not query_weights and not exact_ids and not aliases:
            return []
        lexical_scores: dict[str, tuple[float, KnowledgeRecord, list[str]]] = {}
        record_count = max(len(snapshot.records), 1)
        lexical_weights = {
            term: weight * math.log(1 + (record_count - df + 0.5) / (df + 0.5))
            for term, weight in query_weights.items() if (df := snapshot.document_frequency.get(term, 0))
        }
        k1, b = 1.5, 0.75
        documents = zip(snapshot.records, snapshot.term_frequencies, snapshot.doc_tokens, strict=True) if lexical_weights else ()
        for record, frequencies, doc_tokens in documents:
            if requested_version and record.supported_manim_versions and requested_version not in record.supported_manim_versions:
                continue
            document_length = len(doc_tokens)
            score = 0.0
            for term, query_weight in lexical_weights.items():
                frequency = frequencies.get(term, 0)
                if frequency == 0:
                    continue
                denominator = frequency + k1 * (1 - b + b * document_length / max(snapshot.average_length, 1))
                score += query_weight * frequency * (k1 + 1) / denominator
            if score > 0:
                matched = sorted(term for term in lexical_weights if term in frequencies)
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
                records_by_id = {record.id: record for record in snapshot.records}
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
            records_by_id = {record.id: record for record in snapshot.records}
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
        eligible = {
            component["id"] for component in COMPONENTS
            if supports_manim(component, requested_version)
            and (not category or component["category"].casefold() == category.casefold())
            and (not execution_behavior or component["executionBehavior"] == execution_behavior)
            and (not filtered_tags or filtered_tags.intersection(tag.casefold() for tag in component["tags"]))
        }
        candidates: list[tuple[float, str, list[tuple[float, KnowledgeRecord, list[str]]]]] = []
        maximum_hit_score = max((hit[0] for hits in by_component.values() for hit in hits), default=1.0)
        for component_id in exact_ids - by_component.keys():
            by_component[component_id] = [(maximum_hit_score, _registry_record(COMPONENT_BY_ID[component_id]), [])]
        for component_id in aliases.keys() - by_component.keys():
            by_component[component_id] = [(maximum_hit_score * .5, _registry_record(COMPONENT_BY_ID[component_id]), [])]
        for component_id, hits in by_component.items():
            if component_id not in eligible:
                continue
            ordered_hits = sorted(hits, key=lambda hit: (-hit[0], hit[1].id))
            # The strongest supporting chunk dominates; another independent hit adds confidence.
            raw_score = ordered_hits[0][0] + (0.18 * ordered_hits[1][0] if len(ordered_hits) > 1 else 0)
            component_terms = snapshot.component_terms[component_id]
            metadata_overlap = sum(weight for term, weight in query_weights.items() if term in component_terms)
            raw_score += maximum_hit_score * 0.28 * min(metadata_overlap, 3.0)
            if alias := aliases.get(component_id):
                raw_score += maximum_hit_score * alias.strength
            candidates.append((raw_score, component_id, ordered_hits[:3]))
        candidates.sort(key=lambda item: (item[1] not in exact_ids, -item[0], item[1]))
        maximum = max((candidate[0] for candidate in candidates), default=1.0)
        results: list[dict[str, Any]] = []
        for raw_score, component_id, hits in candidates[:limit]:
            matched = {term for _score, _record, terms in hits for term in terms}
            if alias := aliases.get(component_id):
                matched.add(alias.term)
            matched_terms = sorted(matched)
            results.append({
                "score": 1.0 if component_id in exact_ids else round(raw_score / maximum, 3),
                "component": COMPONENT_BY_ID[component_id], "matchedTerms": matched_terms,
                "evidence": [_evidence(record, round(score / maximum, 4)) for score, record, _ in hits],
                "retrievalMode": "hybrid" if semantic_available else "bm25",
                "matchKind": "exact" if component_id in exact_ids else "ranked",
            })
        if include_dependencies:
            return self._expand_results(results, limit, requested_version, allowed=eligible, seed_limit=max(1, limit // 2))
        return results

    def _expand_results(self, ranked: list[dict[str, Any]], limit: int, version: str | None, *,
                        allowed: set[str] | None = None, seed_limit: int = 12,
                        existing: tuple[str, ...] = (), companions: tuple[str, ...] = (),
                        selected_only: bool = False) -> list[dict[str, Any]]:
        if not ranked:
            return []
        by_id = {match["component"]["id"]: match for match in ranked}
        seeds = list(by_id)[:seed_limit]
        companion_ids = [item for item in companions if supports_manim(COMPONENT_BY_ID[item], version)]
        expanded = component_dependencies.expand(list(dict.fromkeys(seeds + companion_ids)), limit, version,
                                                 existing=existing, allowed=allowed)
        ids = list(dict.fromkeys(expanded + list(by_id)))[:limit]
        preferred = tuple(dict.fromkeys((*existing, *ids)))
        results = []
        for component_id in ids:
            if component_id in by_id:
                match = by_id[component_id]
            else:
                component = COMPONENT_BY_ID[component_id]
                match = {
                    "score": 0.0, "component": component, "matchedTerms": [],
                    "evidence": [_evidence(_registry_record(component), 0.0)],
                    "retrievalMode": ranked[0]["retrievalMode"],
                    "matchKind": "companion" if component_id in companion_ids else "dependency",
                }
            if component_id in expanded and component_id not in seeds and match["matchKind"] != "exact":
                match = {**match, "matchKind": "companion" if component_id in companion_ids else "dependency"}
            dependencies = component_dependencies.describe(component_id, version, preferred, selected_only=selected_only)
            results.append({**match, "dependencies": [item.model_dump(by_alias=True) for item in dependencies]})
        return results

    def generation_candidates(self, query: str, existing: tuple[str, ...]) -> list[dict[str, Any]]:
        version = installed_manim_version()
        ranked = self.search_components(query, limit=12, manim_version=version)
        definitions = [match["component"] for match in ranked]
        objects = [item for item in definitions if any(port["type"] == "mobject" for port in item["outputs"])]
        # These are workflow companions. Port providers are derived separately
        # from the registry, including optional typed overrides for physics.
        companions: list[str] = []
        if objects:
            companions.append("animation.create")
        if any(item["category"] == "Text" for item in objects):
            companions.append("animation.write")
        if any(item["kind"] in {"projectile_path", "kinematic_path", "oscillation_path", "spring_path"} for item in objects):
            companions.extend(("geometry.dot", "animation.move_along_path"))
        if (set(_tokens(query)) & {"move", "shift", "translate", "raise", "transform", "morph"}
                or any(item["kind"] in {"shift", "move_to", "transform"} for item in definitions)):
            companions.extend(("animation.shift", "animation.transform"))
        has_axes = "geometry.axes" in existing or any(item["id"] == "geometry.axes" for item in definitions)
        if has_axes and set(_tokens(query)) & {"point", "label", "mark", "coordinate", "coordinates", "contact"}:
            # Anchored point labels stay on the axes when they move; hand-placed x/y labels do not.
            companions.extend(("typography.coordinate_label", "typography.point_label"))
        return self._expand_results(ranked, 24, version, existing=existing, companions=tuple(companions), selected_only=True)

    def repair_evidence(self, component_ids: list[str], affected: dict[str, set[str]],
                        version: str | None, *, limit: int) -> list[dict[str, Any]]:
        fixes = [_evidence(record, 1.0) for record in self.records
                 if record.kind == "known_error_fix"
                 and any(affected.get(component_id, set()).intersection(record.diagnostic_codes)
                         for component_id in record.component_ids)
                 and (not version or version in record.supported_manim_versions)]
        registry = [_evidence(_registry_record(COMPONENT_BY_ID[item]), 0.0) for item in component_ids]
        return (fixes + registry)[:limit]


knowledge_index = KnowledgeIndex(lazy=True)
