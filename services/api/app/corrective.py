"""Retrieve compatible repair candidates and confine edits to diagnosed graph elements."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from .graph_patches import InvalidPatch
from .registry import COMPONENT_BY_ID, missing_port_capabilities
from .retrieval.dependencies import component_dependencies, supports_manim
from .retrieval.knowledge import KnowledgeIndex, installed_manim_version
from .schemas import (
    CompileResult,
    GeneratedParameter,
    GraphEdge,
    GraphNode,
    GraphRequest,
    NodeGraph,
    RepairEdits,
    TimelineEvent,
    ValidationIssue,
)

_REPLACEABLE = {"component.unknown", "generation.component_not_retrieved"}
_REMOVABLE_EVENTS = {"timeline.missing_node", "timeline.not_animation", "timeline.grouped_child", "timeline.duplicate_event"}


def repair_diagnostics(compiled: CompileResult, supplied: list[str | ValidationIssue]) -> list[ValidationIssue]:
    if compiled.issues:
        return compiled.issues
    # Client messages cannot grant scope. A runtime report can only guide a
    # parameter edit where its source location maps to this compiled graph.
    diagnostics = []
    for issue in supplied:
        if not isinstance(issue, ValidationIssue) or issue.code != "render.runtime" or issue.source_line is None:
            continue
        for entry in compiled.source_map:
            if (entry.node_id == issue.node_id and entry.operation == issue.operation
                    and entry.start_line <= issue.source_line <= entry.end_line and entry.parameters):
                diagnostics.append(issue.model_copy(update={"parameters": entry.parameters, "message": issue.message[:400]}))
                break
    return diagnostics


@dataclass
class RepairPlan:
    issues: list[ValidationIssue]
    replacements: dict[str, list[str]] = field(default_factory=dict)
    parameters: dict[str, set[str]] = field(default_factory=dict)
    inputs: set[tuple[str, str]] = field(default_factory=set)
    edges: set[str] = field(default_factory=set)
    events: set[str] = field(default_factory=set)
    remove_events: set[str] = field(default_factory=set)
    add_event_nodes: set[str] = field(default_factory=set)
    easing_only: set[str] = field(default_factory=set)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def scope(self) -> dict[str, Any]:
        return {"replacementComponents": self.replacements,
                "parameters": {node: sorted(names) for node, names in self.parameters.items()},
                "inputPorts": [{"nodeId": node, "portId": port} for node, port in sorted(self.inputs)],
                "edgeIds": sorted(self.edges), "eventIds": sorted(self.events),
                "removableEventIds": sorted(self.remove_events), "addEventNodeIds": sorted(self.add_event_nodes),
                "easingOnlyEventIds": sorted(self.easing_only)}


def _port(component: dict[str, Any], direction: str, port_id: str) -> dict[str, Any] | None:
    return next((port for port in component[direction] if port["id"] == port_id), None)


def _compatible(output: dict[str, Any] | None, input_port: dict[str, Any] | None) -> bool:
    return bool(output and input_port and output["type"] == input_port["type"]
                and not missing_port_capabilities(output, input_port))


def _fits_replacement(node: GraphNode, component: dict[str, Any], scene: GraphRequest,
                      definitions: dict[str, dict[str, Any]]) -> bool:
    scheduled = any(event.node_id == node.id for event in scene.timeline)
    if scheduled and component["executionBehavior"] != "animation":
        return False
    if not scheduled and component["executionBehavior"] == "animation":
        # A nested animation may have no event of its own.
        if not any(edge.source == node.id and edge.target_handle == "steps" for edge in scene.graph.edges):
            return False
    for edge in scene.graph.edges:
        if edge.source == node.id and edge.target in definitions:
            if not _compatible(_port(component, "outputs", edge.source_handle),
                               _port(definitions[edge.target], "inputs", edge.target_handle)):
                return False
        if edge.target == node.id and edge.source in definitions:
            if not _compatible(_port(definitions[edge.source], "outputs", edge.source_handle),
                               _port(component, "inputs", edge.target_handle)):
                return False
    return True


def plan_repair(index: KnowledgeIndex, scene: GraphRequest, issues: list[ValidationIssue], prompt: str, *,
                protected: GraphRequest | None = None, evidence_limit: int = 24) -> RepairPlan:
    plan = RepairPlan(issues[:60])
    nodes = {node.id: node for node in scene.graph.nodes}
    edges = {edge.id: edge for edge in scene.graph.edges}
    events = {event.id: event for event in scene.timeline}
    if (len(nodes), len(edges), len(events)) != (len(scene.graph.nodes), len(scene.graph.edges), len(scene.timeline)):
        raise InvalidPatch("Repair duplicate IDs before requesting a localized repair.")
    definitions = {node.id: COMPONENT_BY_ID[node.component_id] for node in nodes.values()
                   if node.component_id in COMPONENT_BY_ID}
    locked_nodes = {node.id for node in protected.graph.nodes} if protected else set()
    locked_edges = {edge.id for edge in protected.graph.edges} if protected else set()
    locked_events = {event.id for event in protected.timeline} if protected else set()
    affected: dict[str, set[str]] = defaultdict(set)
    replace_ids: list[str] = []
    for issue in plan.issues:
        node_id = issue.node_id
        edge = edges.get(issue.edge_id) if issue.edge_id not in locked_edges else None
        if edge is not None and issue.code.startswith("edge.") and edge.target not in locked_nodes:
            plan.edges.add(edge.id)
            if edge.target in definitions:
                affected[definitions[edge.target]["id"]].add(issue.code)
                if issue.code == "edge.unknown_input":
                    plan.inputs.update((edge.target, port["id"]) for port in definitions[edge.target]["inputs"])
                else:
                    plan.inputs.add((edge.target, edge.target_handle))
        if node_id is None or node_id in locked_nodes:
            continue
        if node_id in definitions:
            affected[definitions[node_id]["id"]].add(issue.code)
        if issue.code in _REPLACEABLE and node_id in nodes:
            replace_ids.append(node_id)
        elif issue.code.startswith("parameter.") or issue.code == "render.runtime":
            if node_id in definitions:
                names = issue.parameters or tuple(definitions[node_id]["parameters"])
                plan.parameters.setdefault(node_id, set()).update(names)
        elif issue.code in {"port.required", "port.multiple_connections"} and issue.port_id:
            plan.inputs.add((node_id, issue.port_id))
            if issue.code == "port.multiple_connections":
                plan.edges.update(edge.id for edge in edges.values() if edge.id not in locked_edges
                                  and (edge.target, edge.target_handle) == (node_id, issue.port_id))
        elif issue.code == "timeline.missing_event" and node_id in nodes:
            plan.add_event_nodes.add(node_id)
        elif issue.code.startswith("timeline."):
            scoped = {event.id for event in events.values() if event.node_id == node_id
                      and event.id not in locked_events and (not issue.event_id or event.id == issue.event_id)}
            plan.events.update(scoped)
            if issue.code == "timeline.physics_easing":
                plan.easing_only.update(scoped)
            if issue.code in _REMOVABLE_EVENTS:
                plan.remove_events.update(scoped)

    if not (replace_ids or plan.parameters or plan.inputs or plan.edges or plan.events or plan.add_event_nodes):
        raise InvalidPatch("No current diagnostic identifies a supported local repair.", plan.issues)

    version = installed_manim_version()
    # Include the intended operation and the missing ID. Ranking stays bounded
    # even when a graph has many diagnostics.
    query = " ".join((prompt[:600], *(nodes[item].component_id for item in dict.fromkeys(replace_ids)),
                      *(issue.message[:160] for issue in plan.issues[:4])))[:1200]
    matches = index.search_components(query, limit=30, manim_version=version) if replace_ids or plan.inputs else []
    ranked = [item["component"]["id"] for item in matches]
    candidate_ids: dict[str, None] = {}
    for node_id in dict.fromkeys(replace_ids):
        node = nodes[node_id]
        options = [item for item in ranked if item != node.component_id
                   and _fits_replacement(node, COMPONENT_BY_ID[item], scene, definitions)][:6]
        if not options:
            raise InvalidPatch(f"No retrieved component can replace '{node.component_id}' with its current connections.", plan.issues)
        plan.replacements[node_id] = options
        for item in options:
            candidate_ids[item] = None
            plan.inputs.update((node_id, port["id"]) for port in COMPONENT_BY_ID[item]["inputs"] if port["required"])

    # Port-based retrieval can recover a producer even without a text match.
    for target, handle in sorted(plan.inputs):
        consumers = [definitions[target]] if target in definitions else []
        consumers.extend(COMPONENT_BY_ID[item] for item in plan.replacements.get(target, ()))
        for consumer in consumers:
            input_port = _port(consumer, "inputs", handle)
            if input_port is None:
                continue
            providers = {item.component_id: None for item in component_dependencies.providers(input_port, version)}
            existing = [item["id"] for node_id, item in definitions.items() if node_id != target and item["id"] in providers]
            preferred = [*existing, *ranked]
            if input_port["type"] == "mobject" and not input_port.get("requiresCapabilities"):
                preferred.extend(("geometry.circle", "geometry.dot"))
            for item in list(dict.fromkeys(item for item in (*preferred, *providers) if item in providers))[:4]:
                candidate_ids[item] = None

    for item in affected:
        if supports_manim(COMPONENT_BY_ID[item], version):
            candidate_ids[item] = None
    # A parameter-only repair uses the diagnosed component. An orphaned
    # connection or event can be removed with an empty component catalog.
    ids = component_dependencies.expand(list(candidate_ids), 24, version)
    permitted = set(ids)
    plan.replacements = {node_id: [item for item in options if item in permitted]
                         for node_id, options in plan.replacements.items()}
    if any(not options for options in plan.replacements.values()):
        raise InvalidPatch("The repair exceeds the bounded replacement catalog.", plan.issues)
    plan.candidates = [COMPONENT_BY_ID[item] for item in ids]
    plan.evidence = index.repair_evidence(ids, affected, version, limit=evidence_limit)
    return plan


def _parameters(parameters: list[GeneratedParameter]) -> dict[str, Any]:
    values = {entry.name: entry.value for entry in parameters}
    if len(values) != len(parameters):
        raise InvalidPatch("A repair repeats a parameter name.")
    return values


def repair_context(scene: GraphRequest, plan: RepairPlan) -> tuple[NodeGraph, list[TimelineEvent]]:
    """Send the diagnosed blocks and nearby context, with unrelated blocks omitted."""
    related_events = plan.events | {issue.related_event_id for issue in plan.issues if issue.related_event_id}
    focus = {*plan.parameters, *plan.replacements, *plan.add_event_nodes, *(node for node, _ in plan.inputs)}
    focus.update(event.node_id for event in scene.timeline if event.id in related_events)
    for edge in scene.graph.edges:
        if edge.id in plan.edges:
            focus.update((edge.source, edge.target))
    if len(focus) > 48 or len(plan.edges) > 96 or len(related_events) > 60:
        raise InvalidPatch("The diagnostics span too many blocks for one local repair.")

    neighboring = {item for edge in scene.graph.edges if edge.source in focus or edge.target in focus
                   for item in (edge.source, edge.target)}
    candidate_ids = {item["id"] for item in plan.candidates} if plan.inputs else set()
    nodes = sorted(scene.graph.nodes, key=lambda node: (node.id not in focus, node.id not in neighboring))
    nodes = [node for node in nodes if node.id in focus or node.id in neighboring or node.component_id in candidate_ids][:48]
    visible = {node.id for node in nodes}
    edges = sorted(scene.graph.edges, key=lambda edge: edge.id not in plan.edges)
    edges = [edge for edge in edges if edge.id in plan.edges or (edge.source in visible and edge.target in visible)][:96]
    events = sorted(scene.timeline, key=lambda event: event.id not in related_events)
    events = [event for event in events if event.id in related_events or event.node_id in visible][:60]
    return NodeGraph(nodes=nodes, edges=edges), events


def apply_repair_edits(scene: GraphRequest, plan: RepairPlan, edits: RepairEdits) -> GraphRequest:
    nodes = {node.id: node for node in scene.graph.nodes}
    edges = {edge.id: edge for edge in scene.graph.edges}
    events = {event.id: event for event in scene.timeline}
    allowed = {item["id"] for item in plan.candidates}
    edited = set()
    for edit in edits.nodes:
        original = nodes.get(edit.node_id)
        if original is None or edit.node_id in edited:
            raise InvalidPatch("A repair must edit each existing block at most once.")
        edited.add(edit.node_id)
        updates = _parameters(edit.parameters)
        removed = set(edit.remove_parameters)
        if updates.keys() & removed:
            raise InvalidPatch("A repair cannot set and remove the same parameter.")
        values = {**original.parameters, **updates}
        for name in removed:
            values.pop(name, None)
        if edit.component_id is not None:
            if edit.component_id not in plan.replacements.get(edit.node_id, ()):
                raise InvalidPatch(f"Replacement for '{edit.node_id}' was not retrieved for that block.")
            # Carry only parameters accepted by the replacement registry schema.
            specs = COMPONENT_BY_ID[edit.component_id]["parameters"]
            if updates.keys() - specs.keys():
                raise InvalidPatch("A replacement sets a parameter outside its registry schema.")
            values = {name: value for name, value in values.items() if name in specs}
        elif not (updates.keys() | removed) or (updates.keys() | removed) - plan.parameters.get(edit.node_id, set()):
            raise InvalidPatch(f"Parameters on '{edit.node_id}' are outside the diagnostic scope.")
        nodes[edit.node_id] = original.model_copy(update={"component_id": edit.component_id or original.component_id, "parameters": values})

    added: set[str] = set()
    anchor = next((nodes[item] for item, _ in sorted(plan.inputs) if item in nodes), None)
    for position, node in enumerate(edits.add_nodes):
        if node.id in nodes or node.component_id not in allowed or anchor is None:
            raise InvalidPatch("New blocks must come from the retrieved catalog and feed a diagnosed input.")
        nodes[node.id] = GraphNode(id=node.id, componentId=node.component_id, parameters=_parameters(node.parameters),
                                   position={"x": anchor.position.x - 240, "y": anchor.position.y + position * 110})
        added.add(node.id)

    for edge_id in edits.disconnect:
        if edge_id not in plan.edges or edges.pop(edge_id, None) is None:
            raise InvalidPatch("A disconnected wire is outside the diagnostic scope.")
    connected: set[str] = set()
    for connection in edits.connections:
        edge_id = connection.edge_id or str(uuid4())
        if edge_id in connected:
            raise InvalidPatch("A repair edits the same connection twice.")
        connected.add(edge_id)
        if connection.edge_id is not None:
            previous = edges.get(edge_id)
            if previous is None or edge_id not in plan.edges or previous.target != connection.target:
                raise InvalidPatch("A rewired edge must keep its diagnosed destination block.")
        elif (connection.target, connection.target_handle) not in plan.inputs and connection.target not in added:
            raise InvalidPatch("A new wire must feed a diagnosed input or a new dependency.")
        edges[edge_id] = GraphEdge(id=edge_id, **connection.model_dump(by_alias=True, exclude={"edge_id"}))

    # A newly added subgraph must contribute to a repaired input. This
    # excludes extra objects and disconnected additions from a repair.
    required = {node for node, _ in plan.inputs}
    while True:
        sources = {edge.source for edge in edges.values() if edge.target in required and edge.source in added}
        if sources <= required:
            break
        required.update(sources)
    if added - required:
        raise InvalidPatch("Every new block must contribute to a diagnosed input.")

    for event_id in edits.remove_events:
        if event_id not in plan.remove_events or events.pop(event_id, None) is None:
            raise InvalidPatch("A removed event is outside the diagnostic scope.")
    changed_events: set[str] = set()
    for edit in edits.events:
        event_id = edit.event_id or str(uuid4())
        if event_id in changed_events:
            raise InvalidPatch("A repair edits the same timeline event twice.")
        changed_events.add(event_id)
        if edit.event_id is None:
            if edit.node_id not in plan.add_event_nodes:
                raise InvalidPatch("A new timeline event must belong to a block missing its event.")
        elif event_id not in plan.events or event_id not in events or events[event_id].node_id != edit.node_id:
            raise InvalidPatch("An updated event must keep its diagnosed animation block.")
        elif event_id in plan.easing_only and (edit.start, edit.duration) != (events[event_id].start, events[event_id].duration):
            raise InvalidPatch("An analytic easing repair must preserve the event's start and duration.")
        events[event_id] = TimelineEvent(id=event_id, **edit.model_dump(by_alias=True, exclude={"event_id"}))

    if len(nodes) > 300 or len(edges) > 600 or len(events) > 300:
        raise InvalidPatch("The local repair exceeds the scene size limits.")
    candidate = GraphRequest(graph=NodeGraph(nodes=list(nodes.values()), edges=list(edges.values())),
                             timeline=list(events.values()), scene=scene.scene)
    if candidate.graph == scene.graph and candidate.timeline == scene.timeline:
        raise InvalidPatch("The repair made no changes.")
    return candidate
