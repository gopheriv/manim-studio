"""Graph edge typing, port arity, domain wiring checks, scene chain, cycle detection, and animation groups."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..catalog.algebra import ALGEBRA_INPUT_KINDS, algebra_input_error
from ..catalog.animation import ANIMATION_GROUP_KINDS
from ..catalog.network import NETWORK_OPERATION_KINDS, resolve_network_operation
from ..catalog.physics import QUANTITY_LABELS
from ..registry import missing_port_capabilities
from ..schemas import GraphNode, NodeGraph
from ..verification.matrix import exact_matrix_rank
from ..verification.safe_expression import finite_number as _finite_number


def validate_edges(
    graph: NodeGraph,
    by_id: dict[str, GraphNode],
    definitions: dict[str, dict[str, Any]],
    issue: Callable[..., None],
) -> tuple[dict[tuple[str, str], list[str]], dict[str, list[str]]]:
    incoming: dict[tuple[str, str], list[str]] = {}
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in by_id}
    for edge in graph.edges:
        source = by_id.get(edge.source)
        target = by_id.get(edge.target)
        if source is None or target is None:
            issue("edge.missing_node", "Connection references a node that does not exist.", edge_id=edge.id)
            continue
        source_def = definitions.get(source.id)
        target_def = definitions.get(target.id)
        if source_def is None or target_def is None:
            continue
        source_port = next((port for port in source_def["outputs"] if port["id"] == edge.source_handle), None)
        target_port = next((port for port in target_def["inputs"] if port["id"] == edge.target_handle), None)
        if source_port is None:
            issue("edge.unknown_output", f"{source_def['name']} has no output port '{edge.source_handle}'.", edge_id=edge.id)
            continue
        if target_port is None:
            issue("edge.unknown_input", f"{target_def['name']} has no input port '{edge.target_handle}'.", edge_id=edge.id)
            continue
        if source_port["type"] != target_port["type"]:
            issue("edge.type_mismatch", f"Cannot connect {source_port['type']} to {target_port['type']}.", edge_id=edge.id)
            continue
        missing_capabilities = missing_port_capabilities(source_port, target_port)
        if missing_capabilities:
            issue(
                "edge.capability_mismatch",
                f"{source_def['name']} cannot feed {target_def['name']}: its output does not provide "
                f"{', '.join(missing_capabilities)}.",
                edge_id=edge.id,
            )
            continue
        incoming.setdefault((target.id, target_port["id"]), []).append(source.id)
        adjacency[source.id].append(target.id)
    return incoming, adjacency


def validate_port_wiring(
    graph: NodeGraph,
    definitions: dict[str, dict[str, Any]],
    normalized: dict[str, dict[str, Any]],
    invalid_parameters: set[str],
    incoming: dict[tuple[str, str], list[str]],
    issue: Callable[..., None],
) -> None:
    for node_id, definition in definitions.items():
        for port in definition["inputs"]:
            count = len(incoming.get((node_id, port["id"]), []))
            if port["required"] and count == 0:
                issue("port.required", f"{definition['name']} requires a connection to '{port['label']}'.", node_id=node_id, port_id=port["id"])
            if not port["multiple"] and count > 1:
                issue("port.multiple_connections", f"Only one connection can feed '{port['label']}'.", node_id=node_id, port_id=port["id"])

        kind = definition["kind"]
        if kind == "mechanics_quantity_arrow" and sum(len(incoming.get((node_id, key), [])) for key in QUANTITY_LABELS) != 1:
            issue(
                "physics.quantity_input",
                "Connect exactly one force, velocity, acceleration, momentum, or impulse to Physical Quantity Arrow.",
                node_id=node_id,
            )
        if kind in {"mechanics_net_force", "mechanics_force_diagram"} and len(incoming.get((node_id, "forces"), [])) > 12:
            issue("physics.force_count", "Connect at most twelve forces to this block.", node_id=node_id)

        if kind in NETWORK_OPERATION_KINDS and node_id not in invalid_parameters:
            source_ids = incoming.get((node_id, "graph"), [])
            if len(source_ids) == 1:
                topology = normalized[source_ids[0]].get("__network_topology__")
                if topology is not None:
                    try:
                        values = normalized[node_id]
                        values["__network_selection__"] = resolve_network_operation(kind, values, topology)
                    except ValueError as error:
                        issue("parameter.invalid", str(error), node_id=node_id)

        if kind in ALGEBRA_INPUT_KINDS:
            sources = {}
            for port in definition["inputs"]:
                if port["type"] not in {"algebra_vector", "algebra_matrix"}:
                    continue
                source_ids = incoming.get((node_id, port["id"]), [])
                if len(source_ids) == 1 and source_ids[0] not in invalid_parameters:
                    sources[port["id"]] = normalized[source_ids[0]]
            if message := algebra_input_error(kind, sources):
                issue("parameter.invalid", message, node_id=node_id)
            if kind == "algebra_matrix_rank" and "matrix" in sources:
                normalized[node_id]["__matrix_rank__"] = exact_matrix_rank(sources["matrix"]["entries"])

        if kind in {"three_d_tangent_plane", "three_d_surface_mesh"} and node_id not in invalid_parameters:
            surface_ids = incoming.get((node_id, "surface"), [])
            if len(surface_ids) == 1 and surface_ids[0] not in invalid_parameters:
                surface_id = surface_ids[0]
                surface = normalized[surface_id]
                axis_ids = incoming.get((surface_id, "axes"), [])
                if len(axis_ids) == 1:
                    normalized[node_id]["__surface_source__"] = (axis_ids[0], surface)
                if kind == "three_d_tangent_plane":
                    x, y = normalized[node_id]["point"]
                    margin = 0.001
                    if not (
                        surface["x_min"] + margin < x < surface["x_max"] - margin
                        and surface["y_min"] + margin < y < surface["y_max"] - margin
                    ):
                        issue("parameter.invalid", "Choose an interior point on the connected height surface.", node_id=node_id, parameters=("point",))

        if kind in {"text_boxed_term", "text_highlight_term", "text_select_tex_part"} and node_id not in invalid_parameters:
            for source_id in incoming.get((node_id, "equation"), []):
                source_definition = definitions.get(source_id)
                if source_definition and source_definition["kind"] == "math_terms" and source_id not in invalid_parameters:
                    term_count = len(normalized[source_id]["terms"])
                    if normalized[node_id]["term_index"] >= term_count:
                        issue(
                            "edge.invalid_term_index",
                            f"Selected term index {normalized[node_id]['term_index']} is outside the connected equation's {term_count} terms.",
                            edge_id=next(
                                (edge.id for edge in graph.edges if edge.target == node_id and edge.target_handle == "equation" and edge.source == source_id),
                                None,
                            ),
                        )

        if kind == "plot_number_line_point":
            for source_id in incoming.get((node_id, "line"), []):
                source_definition = definitions.get(source_id)
                if source_definition and source_definition["kind"] == "plot_number_line" and source_id not in invalid_parameters:
                    line_values = normalized[source_id]
                    value = normalized[node_id]["value"]
                    if _finite_number(value) and (value < line_values["minimum"] or value > line_values["maximum"]):
                        issue(
                            "edge.value_out_of_range",
                            "The selected point must lie within the connected number line range.",
                            edge_id=next(
                                (edge.id for edge in graph.edges if edge.target == node_id and edge.target_handle == "line" and edge.source == source_id),
                                None,
                            ),
                        )


def validate_scene_chain(
    graph: NodeGraph,
    definitions: dict[str, dict[str, Any]],
    issue: Callable[..., None],
) -> None:
    scene_nodes = {node_id: definition for node_id, definition in definitions.items() if definition["executionBehavior"] == "scene"}
    if not scene_nodes:
        return
    scene_roots = [node_id for node_id, definition in scene_nodes.items() if definition["kind"] == "scene_create"]
    if len(scene_roots) != 1:
        issue("scene.root", "A scene configuration chain must contain exactly one Create Scene node.")
        return
    root_id = scene_roots[0]
    scene_kinds = [definition["kind"] for definition in scene_nodes.values() if definition["kind"] != "scene_create"]
    for kind in sorted({k for k in scene_kinds if scene_kinds.count(k) > 1}):
        name = next(definition["name"] for definition in scene_nodes.values() if definition["kind"] == kind)
        issue("scene.duplicate_setting", f"A scene chain can contain only one '{name}' setting.")

    scene_successor: dict[str, str] = {}
    scene_outgoing: dict[str, list[str]] = {node_id: [] for node_id in scene_nodes}
    for edge in graph.edges:
        if edge.source in scene_nodes and edge.target in scene_nodes and edge.source_handle == "scene" and edge.target_handle == "scene":
            scene_outgoing[edge.source].append(edge.target)
            scene_successor[edge.source] = edge.target
    for node_id, targets in scene_outgoing.items():
        if len(targets) > 1:
            issue("scene.branch", "Scene settings must form one ordered chain; a scene node cannot branch to multiple settings.", node_id=node_id)
    reached: set[str] = set()
    current: str | None = root_id
    while current is not None and current not in reached:
        reached.add(current)
        current = scene_successor.get(current)
    if reached != set(scene_nodes):
        issue("scene.disconnected", "Every scene setting must be connected in order to the Create Scene node.")


def validate_acyclic(adjacency: dict[str, list[str]], issue: Callable[..., None]) -> None:
    """Kahn traversal catches dependency cycles independently of node order."""
    indegree = {node_id: 0 for node_id in adjacency}
    for children in adjacency.values():
        for child in children:
            indegree[child] += 1
    ready = [node_id for node_id, degree in indegree.items() if degree == 0]
    visited = 0
    while ready:
        current = ready.pop()
        visited += 1
        for child in adjacency[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
    if visited != len(adjacency):
        issue("graph.cycle", "Graph dependencies contain a cycle.")


def validate_animation_groups(
    definitions: dict[str, dict[str, Any]],
    incoming: dict[tuple[str, str], list[str]],
    issue: Callable[..., None],
) -> dict[str, str]:
    child_group: dict[str, str] = {}
    for group_id, definition in definitions.items():
        if definition["kind"] not in ANIMATION_GROUP_KINDS:
            continue
        children = incoming.get((group_id, "steps"), [])
        if len(set(children)) < 2 or len(children) > 12:
            issue("group.animation_count", "Connect 2–12 distinct animations to the group.", node_id=group_id)
        for child in children:
            if child in child_group:
                issue("group.animation_owner", "An animation can feed only one group, once.", node_id=child)
            child_group[child] = group_id
        if definition["kind"] != "animation_succession":
            affected: set[str] = set()
            for child in children:
                work = [child]
                seen: set[str] = set()
                objects: set[str] = set()
                while work:
                    current = work.pop()
                    if current in seen:
                        continue
                    seen.add(current)
                    work.extend(incoming.get((current, "steps"), []))
                    for handle in ("object", "tracker", "target"):
                        if handle == "target" and definitions[current]["kind"] == "motion_move_to_target":
                            continue
                        objects.update(incoming.get((current, handle), []))
                if affected.intersection(objects):
                    issue(
                        "group.shared_object",
                        "Overlapping actions in a group must animate different objects or trackers. Use One After Another to play them in order.",
                        node_id=group_id,
                    )
                    break
                affected.update(objects)
    return child_group
