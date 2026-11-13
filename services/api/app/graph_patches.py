"""Reviewable edits to an editor scene, with one validated commit boundary."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from difflib import SequenceMatcher
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue

from .compiler import compile_analysis
from .ir import migrate_editor_scene
from .schemas import (
    ComponentSearchResult,
    GraphEdge,
    GraphNode,
    GraphRequest,
    MathFinding,
    NodeGraph,
    ProjectDocument,
    RetrievalEvidence,
    SceneConfig,
    SceneDocument,
    StrictModel,
    TimelineEvent,
    ValidationIssue,
)
from .visual.contract import FrameSample, VisualFinding


class AddNode(StrictModel):
    op: Literal["add_node"] = "add_node"
    node: GraphNode


class RemoveNode(StrictModel):
    op: Literal["remove_node"] = "remove_node"
    node_id: str


class ReplaceNode(StrictModel):
    op: Literal["replace_node"] = "replace_node"
    node: GraphNode


class UpdateParameters(StrictModel):
    op: Literal["update_parameters"] = "update_parameters"
    node_id: str
    parameters: dict[str, JsonValue]


class ConnectNodes(StrictModel):
    op: Literal["connect"] = "connect"
    edge: GraphEdge
    index: int = Field(ge=0, lt=600)


class DisconnectNodes(StrictModel):
    op: Literal["disconnect"] = "disconnect"
    edge_id: str


class AddEvent(StrictModel):
    op: Literal["add_event"] = "add_event"
    event: TimelineEvent


class RemoveEvent(StrictModel):
    op: Literal["remove_event"] = "remove_event"
    event_id: str


class UpdateTiming(StrictModel):
    op: Literal["update_timing"] = "update_timing"
    event: TimelineEvent


class UpdateSceneSettings(StrictModel):
    op: Literal["update_scene_settings"] = "update_scene_settings"
    scene: SceneConfig


PatchOperation = Annotated[
    AddNode | RemoveNode | ReplaceNode | UpdateParameters | ConnectNodes | DisconnectNodes |
    AddEvent | RemoveEvent | UpdateTiming | UpdateSceneSettings,
    Field(discriminator="op"),
]


class GraphPatch(StrictModel):
    schema_version: Literal["m2m.patch.v1"] = "m2m.patch.v1"
    base_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    project_id: str | None = Field(default=None, max_length=160)
    scene_id: str | None = Field(default=None, max_length=160)
    operations: list[PatchOperation] = Field(max_length=256)
    evidence_ids: list[str] = Field(default_factory=list, max_length=24)
    reason: str = Field(min_length=1, max_length=2000)
    visual_candidate_job_id: UUID | None = Field(default=None, alias="visualCandidateJobId", exclude_if=lambda value: value is None)


class GraphPatchResult(GraphRequest):
    ir_digest: str
    math_findings: list[MathFinding] = Field(default_factory=list, alias="mathFindings")


class PatchApplication(GraphRequest):
    project_id: str | None = Field(default=None, alias="projectId", max_length=160)
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)
    patch: GraphPatch
    proposal_run_id: UUID | None = Field(default=None, alias="proposalRunId")


class AIProposalRequest(GraphRequest):
    mode: Literal["generate", "repair"]
    prompt: str = Field(max_length=1200)
    issues: list[str | ValidationIssue] = Field(default_factory=list, max_length=60)
    project_id: str | None = Field(default=None, alias="projectId", max_length=160)
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)


class VisualRepairSource(StrictModel):
    job_id: str = Field(alias="jobId")
    finding: VisualFinding
    candidate_ir_digest: str = Field(alias="candidateIrDigest")
    changed_node_id: str | None = Field(alias="changedNodeId")
    baseline_findings: list[VisualFinding] = Field(alias="baselineFindings", max_length=24)
    strategy: Literal["label", "viewport"] = "label"
    baseline_samples: list[FrameSample] = Field(default_factory=list, alias="baselineSamples", max_length=12)


class GraphProposalReview(GraphPatchResult):
    patch: GraphPatch
    retrieved_components: list[ComponentSearchResult] = Field(default_factory=list, alias="retrievedComponents")
    repair_evidence: list[RetrievalEvidence] = Field(default_factory=list, alias="repairEvidence", max_length=24)
    visual_repair: VisualRepairSource | None = Field(default=None, alias="visualRepair")
    run_id: UUID | None = Field(default=None, alias="runId", exclude_if=lambda value: value is None)


class CommitScenePatch(StrictModel):
    expected_updated_at: datetime = Field(alias="expectedUpdatedAt")
    patch: GraphPatch
    proposal_run_id: UUID | None = Field(default=None, alias="proposalRunId")


class ScenePatchRevision(StrictModel):
    id: str
    parent_id: str | None
    base_revision: str
    ir_digest: str
    applied_at: datetime
    patch: GraphPatch
    scene: SceneDocument


class CommittedScenePatch(GraphPatchResult):
    project: ProjectDocument
    revision: ScenePatchRevision


class PatchConflict(ValueError):
    pass


class InvalidPatch(ValueError):
    def __init__(self, message: str, issues: list[ValidationIssue] | None = None) -> None:
        super().__init__(message)
        self.issues = issues or [ValidationIssue(code="patch.invalid", message=message)]


def editor_revision(scene: GraphRequest) -> str:
    """Fingerprint the base snapshot, including positions and wire order."""
    payload = {"graph": scene.graph.model_dump(mode="json", by_alias=True),
               "scene": scene.scene.model_dump(mode="json", by_alias=True),
               "timeline": [event.model_dump(mode="json", by_alias=True, exclude={"id"} if "id" not in event.model_fields_set else set())
                            for event in scene.timeline]}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def propose_patch(base: GraphRequest, candidate: GraphRequest, *, reason: str,
                  project_id: str | None = None, scene_id: str | None = None,
                  evidence_ids: list[str] | None = None) -> GraphPatch:
    old_nodes = {node.id: node for node in base.graph.nodes}
    new_nodes = {node.id: node for node in candidate.graph.nodes}
    removed = old_nodes.keys() - new_nodes.keys()
    old_edges = {edge.id: edge for edge in base.graph.edges}
    identical_edges = {edge.id for edge in candidate.graph.edges if old_edges.get(edge.id) == edge
                       and edge.source not in removed and edge.target not in removed}
    before = [edge.id for edge in base.graph.edges if edge.id in identical_edges]
    after = [edge.id for edge in candidate.graph.edges if edge.id in identical_edges]
    kept = {key for match in SequenceMatcher(a=before, b=after, autojunk=False).get_matching_blocks()
            for key in before[match.a:match.a + match.size]}
    operations: list[PatchOperation] = [DisconnectNodes(edge_id=edge.id) for edge in base.graph.edges if edge.id not in kept]

    old_events = {event.id: event for event in base.timeline}
    new_events = {event.id: event for event in candidate.timeline}
    removed_events = {event.id for event in base.timeline if event.id not in new_events
                      or event.node_id in removed or new_events[event.id].node_id != event.node_id}
    operations.extend(RemoveEvent(event_id=event.id) for event in base.timeline if event.id in removed_events)
    operations.extend(RemoveNode(node_id=node.id) for node in base.graph.nodes if node.id in removed)
    for node in candidate.graph.nodes:
        previous = old_nodes.get(node.id)
        if previous is None:
            operations.append(AddNode(node=node))
        elif previous.component_id != node.component_id:
            operations.append(ReplaceNode(node=node.model_copy(update={"position": previous.position})))
        elif previous.parameters != node.parameters:
            operations.append(UpdateParameters(node_id=node.id, parameters=node.parameters))
    operations.extend(ConnectNodes(edge=edge, index=index) for index, edge in enumerate(candidate.graph.edges)
                      if edge.id not in kept)
    for event in candidate.timeline:
        if event.id not in old_events or event.id in removed_events:
            operations.append(AddEvent(event=event))
        elif event != old_events[event.id]:
            operations.append(UpdateTiming(event=event))
    if base.scene != candidate.scene:
        operations.append(UpdateSceneSettings(scene=candidate.scene))
    if len(operations) > 256:
        raise InvalidPatch("The proposal exceeds 256 operations. Split the requested change into smaller edits.")
    return GraphPatch(base_revision=editor_revision(base), project_id=project_id, scene_id=scene_id,
                      operations=operations, evidence_ids=(evidence_ids or [])[:24], reason=reason[:2000])


def apply_graph_patch(request: PatchApplication) -> GraphPatchResult:
    patch = request.patch
    if (request.project_id, request.scene_id) != (patch.project_id, patch.scene_id):
        raise PatchConflict("This proposal belongs to a different project or scene.")
    if editor_revision(request) != patch.base_revision:
        raise PatchConflict("The scene changed after this proposal. Review the current scene and request a new proposal.")
    nodes = {node.id: node for node in request.graph.nodes}
    edges = list(request.graph.edges)
    events = {event.id: event for event in request.timeline}
    scene = request.scene
    if len(nodes) != len(request.graph.nodes) or len(events) != len(request.timeline):
        raise InvalidPatch("Repair duplicate node or event IDs before applying a proposal.")

    def require(condition: bool, message: str) -> None:
        if not condition:
            raise InvalidPatch(message)

    for operation in patch.operations:
        if isinstance(operation, AddNode):
            require(operation.node.id not in nodes, f"Node '{operation.node.id}' already exists.")
            nodes[operation.node.id] = operation.node
        elif isinstance(operation, RemoveNode):
            node_id = operation.node_id
            require(node_id in nodes, f"Node '{node_id}' does not exist.")
            require(all(node_id not in (edge.source, edge.target) for edge in edges), f"Disconnect node '{node_id}' before removing it.")
            require(all(event.node_id != node_id for event in events.values()), f"Remove timeline events for node '{node_id}' first.")
            del nodes[node_id]
        elif isinstance(operation, ReplaceNode):
            previous = nodes.get(operation.node.id)
            require(previous is not None, f"Node '{operation.node.id}' does not exist.")
            assert previous is not None
            require(operation.node.position == previous.position, "Replacing a block must preserve its position.")
            nodes[operation.node.id] = operation.node
        elif isinstance(operation, UpdateParameters):
            node_id = operation.node_id
            require(node_id in nodes, f"Node '{node_id}' does not exist.")
            nodes[node_id] = nodes[node_id].model_copy(update={"parameters": operation.parameters})
        elif isinstance(operation, ConnectNodes):
            edge = operation.edge
            require(all(existing.id != edge.id for existing in edges), f"Connection '{edge.id}' already exists.")
            require(operation.index <= len(edges), f"Connection '{edge.id}' has an invalid insertion position.")
            edges.insert(operation.index, edge)
        elif isinstance(operation, DisconnectNodes):
            require(any(edge.id == operation.edge_id for edge in edges), f"Connection '{operation.edge_id}' does not exist.")
            edges = [edge for edge in edges if edge.id != operation.edge_id]
        elif isinstance(operation, AddEvent):
            require(operation.event.id not in events, f"Timeline event '{operation.event.id}' already exists.")
            events[operation.event.id] = operation.event
        elif isinstance(operation, RemoveEvent):
            require(operation.event_id in events, f"Timeline event '{operation.event_id}' does not exist.")
            del events[operation.event_id]
        elif isinstance(operation, UpdateTiming):
            event = operation.event
            require(event.id in events, f"Timeline event '{event.id}' does not exist.")
            require(events[event.id].node_id == event.node_id, "Updating timing must preserve the animation node.")
            events[event.id] = event
        elif isinstance(operation, UpdateSceneSettings):
            scene = operation.scene

    require(len(events) <= 300, "A scene can contain at most 300 timeline events.")
    graph = NodeGraph(schemaVersion=request.graph.schema_version, nodes=list(nodes.values()), edges=edges)
    timeline = list(events.values())
    analysis = migrate_editor_scene(graph, timeline, scene, project_id=request.project_id, scene_id=request.scene_id)
    compiled = compile_analysis(analysis)
    if analysis.ir is None or not compiled.valid:
        raise InvalidPatch("The proposed edits produce an invalid scene.", compiled.issues)
    return GraphPatchResult(graph=graph, timeline=timeline, scene=scene, ir_digest=analysis.ir.digest(),
                            mathFindings=compiled.math_findings)
