"""Versioned scene semantics and the adapter for existing editor documents."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from pydantic import ConfigDict, Field, JsonValue

from .verification.math import symbolic_claim
from .registry import COMPONENT_BY_ID
from .schemas import GraphEdge, GraphNode, GraphRequest, NodeGraph, SceneConfig, StrictModel, SymbolicClaim, TimelineEvent, ValidationIssue
from .telemetry import stage
from .temporal import EventAccess, event_end, stable_event_ids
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


class IRResource(IRModel):
    node_id: str
    property: Literal["all", "position", "style", "value", "sample"]


class IREvent(IRModel):
    id: str
    node_id: str
    start: float = Field(ge=0, le=3600)
    duration: float = Field(gt=0, le=600)
    easing: Literal["linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"]
    after: tuple[str, ...] = ()
    operation: str | None = None
    end: float | None = None
    read_set: tuple[IRResource, ...] = ()
    write_set: tuple[IRResource, ...] = ()
    composition_policy: Literal["exclusive", "property_disjoint", "parallel", "sequential", "staggered", "repeat", "delay"] | None = None


class CurveConstraint(IRModel):
    kind: Literal["point_on_curve"] = "point_on_curve"
    node_id: str
    axes_id: str
    tracker_id: str


class SymbolicConstraint(IRModel):
    kind: Literal["symbolic"] = "symbolic"
    node_id: str
    source_node_id: str | None = None
    claim: SymbolicClaim
    allow_inconclusive: bool


class GeometricConstraint(IRModel):
    kind: Literal["point_placement"] = "point_placement"
    node_id: str
    point_id: str
    reference_id: str


class ForceConstraint(IRModel):
    kind: Literal["newtons_second_law"] = "newtons_second_law"
    node_id: str
    force_id: str
    mass_id: str
    acceleration_id: str
    allow_inconclusive: bool


class MatrixConstraint(IRModel):
    kind: Literal["matrix_result"] = "matrix_result"
    node_id: str
    calculation_id: str
    expected: tuple[tuple[str, ...], ...]


class PathPositionConstraint(IRModel):
    kind: Literal["path_position"] = "path_position"
    node_id: str
    path_id: str
    time: float
    expected: tuple[float, float]
    tolerance: float
    allow_inconclusive: bool


class TangentConstraint(IRModel):
    kind: Literal["tangent_alignment"] = "tangent_alignment"
    node_id: str
    function_id: str
    line_id: str
    axes_id: str | None
    at_x: float
    allow_inconclusive: bool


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
    constraints: tuple[CurveConstraint | SymbolicConstraint | GeometricConstraint | ForceConstraint | MatrixConstraint
                       | PathPositionConstraint | TangentConstraint, ...] = Field(max_length=300)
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
    with stage("ir_validation") as observation:
        validation = validate_graph(graph, timeline)
        observation["outcome"] = "ok" if validation.valid else "invalid"
        observation["issue_count"] = len(validation.issues)
    if not validation.valid:
        if project_id is not None or scene_id is not None:
            validation.issues = [issue.model_copy(update={"project_id": project_id, "scene_id": scene_id})
                                 for issue in validation.issues]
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

    event_ids = stable_event_ids(timeline)
    after: dict[str, set[str]] = defaultdict(set)
    repeated: set[str] = set()
    constraints = []
    for node in nodes:
        kind = definitions[node.id]["kind"]
        if kind == "control_sequence":
            steps = inputs[node.id, "steps"]
            for predecessor, successor in zip(steps, steps[1:]):
                after[successor].add(event_ids[predecessor])
        if kind == "control_repeat":
            repeated.update(inputs[node.id, "animation"])
        if kind == "point_on_graph":
            constraints.append(CurveConstraint(node_id=node.id, axes_id=inputs[node.id, "axes"][0],
                                               tracker_id=inputs[node.id, "tracker"][0]))
        elif kind == "control_verify_expression":
            source = next(iter(inputs[node.id, "function"]), None)
            values = validation.parameters[node.id]
            constraints.append(SymbolicConstraint(
                node_id=node.id, source_node_id=source, allow_inconclusive=values["allow_inconclusive"],
                claim=symbolic_claim(values, validation.parameters[source]["expression"] if source else None),
            ))
        elif kind == "control_verify_point":
            constraints.append(GeometricConstraint(node_id=node.id, point_id=inputs[node.id, "point"][0],
                                                   reference_id=inputs[node.id, "reference"][0]))
        elif kind == "control_verify_force":
            constraints.append(ForceConstraint(
                node_id=node.id, force_id=inputs[node.id, "force"][0], mass_id=inputs[node.id, "mass"][0],
                acceleration_id=inputs[node.id, "acceleration"][0],
                allow_inconclusive=validation.parameters[node.id]["allow_inconclusive"],
            ))
        elif kind == "control_verify_matrix":
            constraints.append(MatrixConstraint(
                node_id=node.id, calculation_id=inputs[node.id, "calculation"][0],
                expected=tuple(tuple(row) for row in validation.parameters[node.id]["expected"]),
            ))
        elif kind == "control_verify_path_position":
            claim = validation.parameters[node.id]
            constraints.append(PathPositionConstraint(
                node_id=node.id, path_id=inputs[node.id, "trajectory"][0], time=claim["time"],
                expected=tuple(claim["expected"]), tolerance=claim["tolerance"],
                allow_inconclusive=claim["allow_inconclusive"],
            ))
        elif kind == "control_verify_tangent":
            function_id = inputs[node.id, "function"][0]
            constraints.append(TangentConstraint(
                node_id=node.id, function_id=function_id, line_id=inputs[node.id, "line"][0],
                axes_id=next(iter(inputs[function_id, "axes"]), None), at_x=validation.parameters[node.id]["at_x"],
                allow_inconclusive=validation.parameters[node.id]["allow_inconclusive"],
            ))
    temporal = validation.temporal
    assert temporal is not None
    events = []
    for event in sorted(timeline, key=lambda item: (item.start, item.node_id)):
        kind = definitions[event.node_id]["kind"]
        access = temporal.access.get(event.node_id, EventAccess())
        policy = {"animation_group": "parallel", "animation_succession": "sequential",
                  "animation_lagged_start": "staggered", "wait": "delay"}.get(kind, "exclusive")
        if event.node_id in temporal.composed:
            policy = "property_disjoint"
        elif event.node_id in repeated:
            policy = "repeat"
        events.append(IREvent(
            id=event_ids[event.node_id], node_id=event.node_id, start=event.start, duration=event.duration,
            easing=event.easing, after=tuple(sorted(after[event.node_id])), end=float(event_end(event)),
            operation=kind, composition_policy=policy,
            read_set=tuple(IRResource(node_id=item.node_id, property=item.property) for item in sorted(access.reads)),
            write_set=tuple(IRResource(node_id=item.node_id, property=item.property) for item in sorted(access.writes)),
        ))
    three_d = any(
        definition["kind"].startswith(("three_d_", "camera_")) or definition["kind"] == "plot_volume_of_revolution"
        for definition in definitions.values()
    )
    return IRAnalysis(AnimationSceneIR(
        project_id=project_id, scene_id=scene_id, source_graph_version=graph.schema_version,
        nodes=nodes, connections=tuple(connections), events=tuple(events), constraints=tuple(constraints),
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
    if analysis.ir is None:
        return analysis
    # Older v1 files predate the additive temporal metadata. Always derive
    # those values and reject any supplied field that disagrees with them.
    by_id = {event.id: event for event in analysis.ir.events}
    derived_fields = {"operation", "end", "composition_policy", "read_set", "write_set"}
    imported_events = tuple(event.model_copy(update={
        field: getattr(by_id[event.id], field) for field in derived_fields - event.model_fields_set
    }) for event in ir.events)
    if analysis.ir.canonical_bytes() != ir.model_copy(update={"events": imported_events}).canonical_bytes():
        return IRAnalysis(None, ValidationOutcome(issues=[ValidationIssue(
            code="ir.noncanonical", message="Scene IR does not match its validated registry metadata and canonical order.",
        )], parameters={}))
    return analysis
