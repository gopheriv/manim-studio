"""Scene graph validation orchestrator composing parameter, topology, timeline, temporal, and math checks."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..bindings import check_bindings
from ..placement import can_be_placed
from ..schemas import MathFinding, NodeGraph, TimelineEvent, ValidationIssue
from ..temporal import TemporalAnalysis, analyze_timeline
from ..verification.math import verify_scene_math
from .parameters import validate_node_parameters
from .timeline import REPEATABLE_ANIMATION_KINDS, validate_timeline_and_controls
from .topology import (
    validate_acyclic,
    validate_animation_groups,
    validate_edges,
    validate_port_wiring,
    validate_scene_chain,
)


@dataclass
class ValidationOutcome:
    issues: list[ValidationIssue]
    parameters: dict[str, dict[str, Any]]
    temporal: TemporalAnalysis | None = None
    math_findings: list[MathFinding] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.issues


def validate_graph(graph: NodeGraph, timeline: list[TimelineEvent]) -> ValidationOutcome:
    issues: list[ValidationIssue] = []
    by_id = {node.id: node for node in graph.nodes}

    def issue(
        code: str,
        message: str,
        *,
        node_id: str | None = None,
        edge_id: str | None = None,
        port_id: str | None = None,
        event_id: str | None = None,
        parameters: tuple[str, ...] = (),
    ) -> None:
        issues.append(
            ValidationIssue(
                code=code,
                message=message,
                nodeId=node_id,
                edgeId=edge_id,
                portId=port_id,
                eventId=event_id,
                parameters=parameters,
            )
        )

    if len(by_id) != len(graph.nodes):
        issue("graph.duplicate_node", "Node IDs must be unique.")
    if len({edge.id for edge in graph.edges}) != len(graph.edges):
        issue("graph.duplicate_edge", "Edge IDs must be unique.")

    definitions, normalized, invalid_parameters = validate_node_parameters(graph, issue)
    incoming, adjacency = validate_edges(graph, by_id, definitions, issue)
    validate_port_wiring(graph, definitions, normalized, invalid_parameters, incoming, issue)
    validate_scene_chain(graph, definitions, issue)
    check_bindings(graph, definitions, incoming, adjacency, issue)
    validate_acyclic(adjacency, issue)
    for node in graph.nodes:
        if node.placement is not None and node.id in definitions and not can_be_placed(
                definitions[node.id], [handle for owner, handle in incoming if owner == node.id]):
            issue("placement.not_free", f"{definitions[node.id]['name']} gets its place from another block or the 3D scene, "
                  "so it cannot be placed by itself.", node_id=node.id)
    child_group = validate_animation_groups(definitions, incoming, issue)
    validate_timeline_and_controls(graph, timeline, by_id, definitions, child_group, issue)

    temporal = None
    if not issues:
        temporal = analyze_timeline(definitions, incoming, timeline)
        issues.extend(temporal.issues)
    math_findings: list[MathFinding] = []
    if not issues:
        math_findings, math_issues = verify_scene_math(definitions, normalized, incoming)
        issues.extend(math_issues)
    return ValidationOutcome(issues=issues, parameters=normalized, temporal=temporal, math_findings=math_findings)


__all__ = ["REPEATABLE_ANIMATION_KINDS", "ValidationOutcome", "validate_graph"]
