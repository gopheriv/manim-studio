"""Versioned scene semantics and the adapter for existing editor documents."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from pydantic import ConfigDict, Field, JsonValue

from .registry import COMPONENT_BY_ID
from .schemas import GraphEdge, GraphNode, GraphRequest, NodeGraph, SceneConfig, StrictModel, TimelineEvent, ValidationIssue
from .validator import ValidationOutcome, validate_graph


class IRModel(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class IRNode(IRModel):
    id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    component_id: str = Field(max_length=100)
    component_version: str = Field(max_length=40)
    behavior: Literal["object", "animation", "scene", "control"]
    parameters: dict[str, JsonValue]


class IRPort(IRModel):
    node_id: str
    handle: str
    type: str
    capabilities: tuple[str, ...] = ()


class IRConnection(IRModel):
    id: str = Field(min_length=1, max_length=160)
    source: IRPort
    target: IRPort
    order: int = Field(ge=0, lt=600)


class IREvent(IRModel):
    id: str
    node_id: str
    start: float = Field(ge=0, le=3600)
    duration: float = Field(gt=0, le=600)
    easing: Literal["linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"]
    after: tuple[str, ...] = ()


class CurveConstraint(IRModel):
    kind: Literal["point_on_curve"] = "point_on_curve"
    node_id: str
    axes_id: str
    tracker_id: str


class RendererIR(IRModel):
    engine: Literal["manim_ce"] = "manim_ce"
    engine_version: Literal["0.21.0"] = "0.21.0"
    renderer: Literal["cairo"] = "cairo"
    scene_class: Literal["Scene", "ThreeDScene"] = "Scene"


class AnimationSceneIR(IRModel):
    schema_version: Literal["m2m.ir.v1"] = "m2m.ir.v1"
    project_id: str | None = Field(default=None, max_length=160)
    scene_id: str | None = Field(default=None, max_length=160)
    source_graph_version: Literal["1.0.0"] = "1.0.0"
    nodes: tuple[IRNode, ...] = Field(max_length=300)
    connections: tuple[IRConnection, ...] = Field(max_length=600)
    events: tuple[IREvent, ...] = Field(max_length=300)
    constraints: tuple[CurveConstraint, ...] = Field(max_length=300)
    config: SceneConfig
    backend: RendererIR

    def canonical_bytes(self) -> bytes:
        return json.dumps(self.model_dump(mode="json", by_alias=True), sort_keys=True,
                          separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()


class IRMigrationRequest(GraphRequest):
    project_id: str | None = Field(default=None, alias="projectId", max_length=160)
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)


class IRMigrationResponse(StrictModel):
    ir: AnimationSceneIR
    digest: str


@dataclass(frozen=True)
class IRAnalysis:
    ir: AnimationSceneIR | None
    validation: ValidationOutcome


def migrate_editor_scene(graph: NodeGraph, timeline: list[TimelineEvent], config: SceneConfig, *,
                         project_id: str | None = None, scene_id: str | None = None) -> IRAnalysis:
    validation = validate_graph(graph, timeline)
    if not validation.valid:
        return IRAnalysis(None, validation)
    definitions = {node.id: COMPONENT_BY_ID[node.component_id] for node in graph.nodes}
    nodes = tuple(IRNode(
        id=node.id, component_id=node.component_id, component_version=definitions[node.id]["version"],
        behavior=definitions[node.id]["executionBehavior"],
        parameters={key: validation.parameters[node.id][key] for key in definitions[node.id]["parameters"]},
    ) for node in sorted(graph.nodes, key=lambda item: item.id))

    connections = []
    inputs: dict[tuple[str, str], list[str]] = defaultdict(list)
    for edge in sorted(graph.edges, key=lambda item: (item.target, item.target_handle)):
        source = next(port for port in definitions[edge.source]["outputs"] if port["id"] == edge.source_handle)
        target = next(port for port in definitions[edge.target]["inputs"] if port["id"] == edge.target_handle)
        peers = inputs[edge.target, edge.target_handle]
        connections.append(IRConnection(
            id=edge.id,
            source=IRPort(node_id=edge.source, handle=edge.source_handle, type=source["type"],
                          capabilities=tuple(sorted(source.get("capabilities", [])))),
            target=IRPort(node_id=edge.target, handle=edge.target_handle, type=target["type"],
                          capabilities=tuple(sorted(target.get("requiresCapabilities", [])))),
            order=len(peers),
        ))
        peers.append(edge.source)

    event_ids = {event.node_id: event.id for event in timeline if "id" in event.model_fields_set}
    assigned = set(event_ids.values())
    for event in sorted(timeline, key=lambda item: item.node_id):
        if event.node_id not in event_ids:
            generated = f"event:{event.node_id}"
            while generated in assigned:
                generated += ":"
            assigned.add(generated)
            event_ids[event.node_id] = generated
    after: dict[str, set[str]] = defaultdict(set)
    constraints = []
    for node in nodes:
        kind = definitions[node.id]["kind"]
        if kind == "control_sequence":
            steps = inputs[node.id, "steps"]
            for predecessor, successor in zip(steps, steps[1:]):
                after[successor].add(event_ids[predecessor])
        if kind == "point_on_graph":
            constraints.append(CurveConstraint(node_id=node.id, axes_id=inputs[node.id, "axes"][0],
                                               tracker_id=inputs[node.id, "tracker"][0]))
    events = tuple(IREvent(
        id=event_ids[event.node_id], node_id=event.node_id, start=event.start, duration=event.duration,
        easing=event.easing, after=tuple(sorted(after[event.node_id])),
    ) for event in sorted(timeline, key=lambda item: (item.start, item.node_id)))
    three_d = any(
        definition["kind"].startswith(("three_d_", "camera_")) or definition["kind"] == "plot_volume_of_revolution"
        for definition in definitions.values()
    )
    return IRAnalysis(AnimationSceneIR(
        project_id=project_id, scene_id=scene_id, source_graph_version=graph.schema_version,
        nodes=nodes, connections=tuple(connections), events=events, constraints=tuple(constraints),
        config=config, backend=RendererIR(scene_class="ThreeDScene" if three_d else "Scene"),
    ), validation)


def to_editor_scene(ir: AnimationSceneIR) -> GraphRequest:
    """Recover executable graph semantics. Canvas positions belong to the editor."""
    graph = NodeGraph(schemaVersion=ir.source_graph_version, nodes=[
        GraphNode(id=node.id, componentId=node.component_id, parameters=node.parameters) for node in ir.nodes
    ], edges=[GraphEdge(id=edge.id, source=edge.source.node_id, target=edge.target.node_id,
                       sourceHandle=edge.source.handle, targetHandle=edge.target.handle)
              for edge in ir.connections])
    events = [TimelineEvent(id=event.id, nodeId=event.node_id, start=event.start, duration=event.duration,
                            easing=event.easing) for event in ir.events]
    return GraphRequest(graph=graph, timeline=events, scene=ir.config)


def validate_imported_ir(ir: AnimationSceneIR) -> IRAnalysis:
    """Re-derive trusted metadata before executing externally supplied IR."""
    editor = to_editor_scene(ir)
    analysis = migrate_editor_scene(editor.graph, editor.timeline, editor.scene,
                                    project_id=ir.project_id, scene_id=ir.scene_id)
    if analysis.ir is not None and analysis.ir.canonical_bytes() != ir.canonical_bytes():
        return IRAnalysis(None, ValidationOutcome(issues=[ValidationIssue(
            code="ir.noncanonical", message="Scene IR does not match its validated registry metadata and canonical order.",
        )], parameters={}))
    return analysis
