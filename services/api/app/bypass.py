"""Blocks that an author leaves out for the moment.

A muted block stays in the project but not in the video, and so does everything that cannot exist without it. When any
block is solo, only the solo blocks, what they are made of and the animations that use them are left. Every other part
of the program sees the scene that is left, so a scene without these marks is not changed in any way."""
from __future__ import annotations

from .bindings import source_ids
from .registry import COMPONENT_BY_ID
from .schemas import NodeGraph, TimelineEvent


def _definition(component_id: str) -> dict:
    return COMPONENT_BY_ID.get(component_id, {"inputs": [], "executionBehavior": "object"})


def bypassed_nodes(graph: NodeGraph) -> set[str]:
    marks = {node.id: node.bypass for node in graph.nodes if node.bypass is not None}
    if not marks:
        return set()
    definitions = {node.id: _definition(node.component_id) for node in graph.nodes}
    sources: dict[str, list[str]] = {node_id: [] for node_id in definitions}
    targets: dict[str, list[str]] = {node_id: [] for node_id in definitions}
    for edge in graph.edges:
        if edge.source in definitions and edge.target in definitions:
            sources[edge.target].append(edge.source)
            targets[edge.source].append(edge.target)
    followed = {node.id: source_ids(node.bindings or {}) & set(definitions) for node in graph.nodes}
    for node_id, others in followed.items():
        sources[node_id].extend(others)
        for other in others:
            targets[other].append(node_id)

    def reach(start: set[str], neighbours: dict[str, list[str]], allowed=lambda _node: True) -> set[str]:
        found, waiting = set(start), list(start)
        while waiting:
            for other in neighbours[waiting.pop()]:
                if other not in found and allowed(other):
                    found.add(other)
                    waiting.append(other)
        return found

    gone = {node_id for node_id, mark in marks.items() if mark == "mute"}
    solo = {node_id for node_id, mark in marks.items() if mark == "solo"}
    if solo:
        # What a solo block is made of, and the animations that show it, with what those need in turn.
        kept = reach(solo, sources)
        moving = {node_id for node_id, item in definitions.items() if item["executionBehavior"] == "animation"}
        kept |= reach(kept, targets, moving.__contains__)
        kept = reach(kept, sources)
        gone |= {node_id for node_id, item in definitions.items() if node_id not in kept and item["executionBehavior"] != "scene"}

    required = {node_id: {port["id"] for port in item["inputs"] if port.get("required")} for node_id, item in definitions.items()}
    feeding: dict[tuple[str, str], set[str]] = {}
    for edge in graph.edges:
        if edge.source in definitions and edge.target in definitions and edge.target_handle in required[edge.target]:
            feeding.setdefault((edge.target, edge.target_handle), set()).add(edge.source)
    changed = True
    while changed:
        lost = {target for (target, _), feeds in feeding.items() if target not in gone and feeds <= gone}
        # A value that an expression follows is needed as much as a required input.
        lost |= {node_id for node_id, others in followed.items() if node_id not in gone and others & gone}
        changed = bool(lost)
        gone |= lost
    return gone


def active_scene(graph: NodeGraph, timeline: list[TimelineEvent]) -> tuple[NodeGraph, list[TimelineEvent]]:
    """The blocks, wires and events that make the video. The same objects when nothing is left out."""
    if not any(node.bypass for node in graph.nodes):
        return graph, timeline
    gone = bypassed_nodes(graph)
    return graph.model_copy(update={
        "nodes": [node.model_copy(update={"bypass": None}) for node in graph.nodes if node.id not in gone],
        "edges": [edge for edge in graph.edges if edge.source not in gone and edge.target not in gone],
    }), [event for event in timeline if event.node_id not in gone]
