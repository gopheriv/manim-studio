from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass
from typing import Any

from .registry import COMPONENT_BY_ID
from .catalog_algebra import ALGEBRA_INPUT_KINDS, algebra_input_error
from .catalog_animation import ANIMATION_GROUP_KINDS
from .catalog_network import NETWORK_OPERATION_KINDS, NETWORK_SOURCE_KINDS, build_network_topology, resolve_network_operation
from .catalog_physics import QUANTITY_LABELS
from .catalog_statistics import statistics_parameter_error
from .catalog_three_d import three_d_parameter_error
from .schemas import NodeGraph, TimelineEvent, ValidationIssue


SAFE_FUNCTIONS = {"sin", "cos", "tan", "exp", "log", "sqrt", "abs"}
SAFE_AST = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
            ast.USub, ast.UAdd, ast.Name, ast.Load, ast.Constant, ast.Call)
ALLOWED_FORMULA_COMMANDS = {"frac", "sqrt", "pi", "theta", "alpha", "beta", "gamma", "cdot", "times",
                           "sin", "cos", "tan", "log", "sum", "int", "left", "right", "infty", "pm", "le", "ge"}
FORMULA_PATTERN = re.compile(r"^[A-Za-z0-9 +\-*/=^_(){}\[\].,\\]+$")
REPEATABLE_ANIMATION_KINDS = {"indicate", "wiggle", "flash", "circumscribe"}


@dataclass
class ValidationOutcome:
    issues: list[ValidationIssue]
    parameters: dict[str, dict[str, Any]]

    @property
    def valid(self) -> bool:
        return not self.issues


def _finite_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _check_expression(expression: str, variables: set[str] | None = None) -> str | None:
    allowed_variables = variables or {"x"}
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return "Use a valid expression in x, such as x**2 or sin(x)."
    nodes = list(ast.walk(tree))
    if len(nodes) > 80:
        return "Expression is too complex; keep it under 80 syntax nodes."
    function_names = {id(node.func) for node in nodes if isinstance(node, ast.Call)}
    for node in nodes:
        if not isinstance(node, SAFE_AST):
            return f"Expression contains unsupported syntax: {type(node).__name__}."
        if isinstance(node, ast.Name) and node.id not in allowed_variables and (id(node) not in function_names or node.id not in SAFE_FUNCTIONS):
            return f"Expression name '{node.id}' is not supported."
        if isinstance(node, ast.Constant) and not _finite_number(node.value):
            return "Use finite numeric constants in function expressions."
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_FUNCTIONS:
                return "Only sin, cos, tan, exp, log, sqrt, and abs function calls are supported."
            if node.keywords or len(node.args) != 1:
                return "Function expressions take exactly one positional argument."
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            exponent = node.right
            if isinstance(exponent, ast.UnaryOp) and isinstance(exponent.op, ast.USub):
                exponent = exponent.operand
                sign = -1
            else:
                sign = 1
            if not isinstance(exponent, ast.Constant) or not isinstance(exponent.value, (int, float)):
                return "Use a numeric exponent between -12 and 12."
            if abs(sign * exponent.value) > 12:
                return "Use a numeric exponent between -12 and 12."
    return None


def _check_parameter(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    kind = spec["type"]
    if kind in {"number", "integer"}:
        if not _finite_number(value):
            return f"'{name}' must be a finite {kind}."
        if kind == "integer" and int(value) != value:
            return f"'{name}' must be an integer."
        if "min" in spec and value < spec["min"]:
            return f"'{name}' must be at least {spec['min']}."
        if "max" in spec and value > spec["max"]:
            return f"'{name}' must be at most {spec['max']}."
    elif kind == "color":
        if not isinstance(value, str) or re.fullmatch(r"#[0-9a-fA-F]{6}", value) is None:
            return f"'{name}' must be a six-digit hex color such as #58a6ff."
    elif kind == "text":
        if not isinstance(value, str) or not value.strip():
            return f"'{name}' must be non-empty text."
        if len(value) > spec.get("max_length", 1000):
            return f"'{name}' exceeds {spec['max_length']} characters."
    elif kind == "text_list":
        if not isinstance(value, list) or not spec.get("min_items", 0) <= len(value) <= spec.get("max_items", 100):
            return f"'{name}' must contain between {spec.get('min_items')} and {spec.get('max_items')} text items."
        if any(not isinstance(item, str) or not item.strip() or len(item) > spec.get("max_length", 120)
               for item in value):
            return f"Every item in '{name}' must be non-empty text within {spec.get('max_length', 120)} characters."
    elif kind == "number_list":
        if not isinstance(value, list) or not spec.get("min_items", 0) <= len(value) <= spec.get("max_items", 100):
            return f"'{name}' must contain between {spec.get('min_items')} and {spec.get('max_items')} numbers."
        if any(not _finite_number(item) for item in value):
            return f"Every item in '{name}' must be a finite number."
        if "min_value" in spec and any(item < spec["min_value"] for item in value):
            return f"Every item in '{name}' must be at least {spec['min_value']}."
        if "max_value" in spec and any(item > spec["max_value"] for item in value):
            return f"Every item in '{name}' must be at most {spec['max_value']}."
    elif kind == "color_list":
        if not isinstance(value, list) or not spec.get("min_items", 0) <= len(value) <= spec.get("max_items", 100):
            return f"'{name}' must contain between {spec.get('min_items')} and {spec.get('max_items')} colors."
        if any(not isinstance(item, str) or re.fullmatch(r"#[0-9a-fA-F]{6}", item) is None for item in value):
            return f"Every item in '{name}' must be a six-digit hex color such as #58a6ff."
    elif kind == "text_matrix":
        if not isinstance(value, list) or not spec.get("min_rows", 1) <= len(value) <= spec.get("max_rows", 20):
            return f"'{name}' has an unsupported number of rows."
        if any(not isinstance(row, list) or not row for row in value):
            return f"'{name}' must be a rectangular table of text."
        width = len(value[0])
        if any(len(row) != width for row in value) or not spec.get("min_cols", 1) <= width <= spec.get("max_cols", 20):
            return f"'{name}' must be rectangular and have a supported number of columns."
        if any(not isinstance(cell, str) or not cell.strip() or len(cell) > spec.get("max_length", 120)
               for row in value for cell in row):
            return f"Every cell in '{name}' must be non-empty text within {spec.get('max_length', 120)} characters."
    elif kind == "enum":
        if value not in spec.get("options", []):
            return f"'{name}' must be one of: {', '.join(spec.get('options', []))}."
    elif kind == "boolean":
        if not isinstance(value, bool):
            return f"'{name}' must be true or false."
    elif kind in {"vector", "vector3"}:
        size = 2 if kind == "vector" else 3
        if not isinstance(value, list) or len(value) != size or not all(_finite_number(item) for item in value):
            return f"'{name}' must contain exactly {'two' if size == 2 else 'three'} finite numbers."
        if "min_value" in spec and any(item < spec["min_value"] for item in value):
            return f"Every coordinate in '{name}' must be at least {spec['min_value']}."
        if "max_value" in spec and any(item > spec["max_value"] for item in value):
            return f"Every coordinate in '{name}' must be at most {spec['max_value']}."
    elif kind == "vector_list":
        if not isinstance(value, list) or not spec.get("min_items", 0) <= len(value) <= spec.get("max_items", 100):
            return f"'{name}' must contain between {spec.get('min_items')} and {spec.get('max_items')} points."
        if any(not isinstance(point, list) or len(point) != 2 or not all(_finite_number(axis) for axis in point) for point in value):
            return f"Every point in '{name}' must contain two finite numbers."
    elif kind == "matrix":
        if not isinstance(value, list) or not spec.get("min_rows", 1) <= len(value) <= spec.get("max_rows", 20):
            return f"'{name}' has an unsupported number of rows."
        if any(not isinstance(row, list) or not row or any(not _finite_number(cell) for cell in row) for row in value):
            return f"'{name}' must be a rectangular matrix of finite numbers."
        width = len(value[0])
        if any(len(row) != width for row in value) or not spec.get("min_cols", 1) <= width <= spec.get("max_cols", 20):
            return f"'{name}' must be rectangular and have a supported number of columns."
        if "min_value" in spec and any(cell < spec["min_value"] for row in value for cell in row):
            return f"Every entry in '{name}' must be at least {spec['min_value']}."
        if "max_value" in spec and any(cell > spec["max_value"] for row in value for cell in row):
            return f"Every entry in '{name}' must be at most {spec['max_value']}."
    elif kind in {"expression", "expression2d", "expression_theta", "expression_t", "expression_uv", "expression_z", "expression_xt", "expression_ab"}:
        if not isinstance(value, str) or len(value) > spec.get("max_length", 120):
            return f"'{name}' must be a short expression string."
        variables = {"expression2d": {"x", "y"}, "expression_theta": {"theta"},
                     "expression_t": {"t"}, "expression_uv": {"u", "v"}, "expression_z": {"z"},
                     "expression_xt": {"x", "t"}, "expression_ab": {"a", "b"}}.get(kind, {"x"})
        return _check_expression(value, variables)
    elif kind == "formula":
        if not isinstance(value, str) or not value.strip() or len(value) > spec.get("max_length", 120):
            return f"'{name}' must be a non-empty formula within {spec.get('max_length', 120)} characters."
        if not FORMULA_PATTERN.fullmatch(value):
            return "Formula contains characters outside the supported math subset."
        commands = re.findall(r"\\([A-Za-z]+)", value)
        unsupported = sorted(set(commands) - ALLOWED_FORMULA_COMMANDS)
        if unsupported:
            return f"Formula command(s) not supported: {', '.join(unsupported)}."
    return None


def validate_graph(graph: NodeGraph, timeline: list[TimelineEvent]) -> ValidationOutcome:
    issues: list[ValidationIssue] = []
    by_id = {node.id: node for node in graph.nodes}
    definitions: dict[str, dict[str, Any]] = {}
    normalized: dict[str, dict[str, Any]] = {}
    invalid_parameters: set[str] = set()

    def issue(code: str, message: str, *, node_id: str | None = None, edge_id: str | None = None) -> None:
        issues.append(ValidationIssue(code=code, message=message, nodeId=node_id, edgeId=edge_id))

    if len(by_id) != len(graph.nodes):
        issue("graph.duplicate_node", "Node IDs must be unique.")
    if len({edge.id for edge in graph.edges}) != len(graph.edges):
        issue("graph.duplicate_edge", "Edge IDs must be unique.")

    for node in graph.nodes:
        definition = COMPONENT_BY_ID.get(node.component_id)
        if definition is None:
            issue("component.unknown", f"Unknown component '{node.component_id}'.", node_id=node.id)
            continue
        definitions[node.id] = definition
        parameter_specs = definition["parameters"]
        unknown = sorted(set(node.parameters) - set(parameter_specs))
        for name in unknown:
            issue("parameter.unknown", f"'{name}' is not a parameter of {definition['name']}.", node_id=node.id)
        values = {name: spec["default"] for name, spec in parameter_specs.items()}
        values.update((name, value) for name, value in node.parameters.items() if name in parameter_specs)
        normalized[node.id] = values
        invalid_value = False
        for name, spec in parameter_specs.items():
            message = _check_parameter(name, values[name], spec)
            if message:
                invalid_value = True
                invalid_parameters.add(node.id)
                issue("parameter.invalid", message, node_id=node.id)
        if invalid_value:
            continue
        if message := statistics_parameter_error(definition["kind"], values):
            issue("parameter.invalid", message, node_id=node.id)
        if message := three_d_parameter_error(definition["kind"], values):
            issue("parameter.invalid", message, node_id=node.id)
        if definition["kind"] in NETWORK_SOURCE_KINDS:
            try:
                values["__network_topology__"] = build_network_topology(definition["kind"], values)
            except ValueError as error:
                issue("parameter.invalid", str(error), node_id=node.id)
        if definition["kind"] == "star" and values["inner_radius"] >= values["outer_radius"]:
            issue("parameter.invalid", "'inner_radius' must be smaller than 'outer_radius'.", node_id=node.id)
        if definition["kind"] in {"annulus", "annular_sector"} and values["inner_radius"] >= values["outer_radius"]:
            issue("parameter.invalid", "'inner_radius' must be smaller than 'outer_radius'.", node_id=node.id)
        if definition["kind"] == "secant_line" and values["alpha_start"] >= values["alpha_end"]:
            issue("parameter.invalid", "'alpha_start' must be smaller than 'alpha_end'.", node_id=node.id)
        if definition["kind"] in {"axes", "number_plane"}:
            if values["x_min"] >= values["x_max"] or values["y_min"] >= values["y_max"]:
                issue("parameter.invalid", "Each minimum must be smaller than its corresponding maximum.", node_id=node.id)
        if definition["kind"] == "projectile_path" and values["gravity"] <= 0:
            issue("parameter.invalid", "Gravity must be greater than zero for a projectile trajectory.", node_id=node.id)
        if definition["kind"] == "matrix_entry_label":
            entries = values["entries"]
            if (isinstance(entries, list) and entries and
                    isinstance(values["row"], int) and not isinstance(values["row"], bool) and
                    isinstance(values["column"], int) and not isinstance(values["column"], bool) and
                    (values["row"] >= len(entries) or
                     values["column"] >= (len(entries[0]) if entries and entries[0] else 0))):
                issue("parameter.invalid", "The selected matrix row and column must identify an existing entry.", node_id=node.id)
        if definition["kind"] == "number_line_labels":
            if _finite_number(values["minimum"]) and _finite_number(values["maximum"]) and values["minimum"] >= values["maximum"]:
                issue("parameter.invalid", "The number line minimum must be smaller than its maximum.", node_id=node.id)
            elif isinstance(values["values"], list) and _finite_number(values["minimum"]) and _finite_number(values["maximum"]) and any(
                _finite_number(value) and (value < values["minimum"] or value > values["maximum"])
                for value in values["values"]
            ):
                issue("parameter.invalid", "Every label value must fall within the number line range.", node_id=node.id)
        if (definition["kind"] == "text_legend" and isinstance(values["labels"], list)
                and isinstance(values["colors"], list) and len(values["labels"]) != len(values["colors"])):
            issue("parameter.invalid", "A color is required for each legend label.", node_id=node.id)
        if definition["kind"] == "plot_bar_plot" and isinstance(values["values"], list) and isinstance(values["labels"], list) and len(values["values"]) != len(values["labels"]):
            issue("parameter.invalid", "Each bar value needs one matching label.", node_id=node.id)
        range_pairs = (("x_min", "x_max"), ("y_min", "y_max"), ("z_min", "z_max"), ("left", "right"),
                       ("bottom", "top"), ("t_min", "t_max"), ("theta_min", "theta_max"), ("u_min", "u_max"), ("v_min", "v_max"),
                       ("minimum", "maximum"), ("minimum_index", "maximum_index"))
        for lower, upper in range_pairs:
            if lower in values and upper in values and _finite_number(values[lower]) and _finite_number(values[upper]) and values[lower] >= values[upper]:
                issue("parameter.invalid", f"'{lower}' must be smaller than '{upper}'.", node_id=node.id)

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
        required_capabilities = set(target_port.get("requiresCapabilities", []))
        available_capabilities = set(source_port.get("capabilities", []))
        missing_capabilities = sorted(required_capabilities - available_capabilities)
        if missing_capabilities:
            issue("edge.capability_mismatch",
                  f"{source_def['name']} cannot feed {target_def['name']}: its output does not provide "
                  f"{', '.join(missing_capabilities)}.", edge_id=edge.id)
            continue
        key = (target.id, target_port["id"])
        incoming.setdefault(key, []).append(source.id)
        adjacency[source.id].append(target.id)

    for node_id, definition in definitions.items():
        for port in definition["inputs"]:
            count = len(incoming.get((node_id, port["id"]), []))
            if port["required"] and count == 0:
                issue("port.required", f"{definition['name']} requires a connection to '{port['label']}'.", node_id=node_id)
            if not port["multiple"] and count > 1:
                issue("port.multiple_connections", f"Only one connection can feed '{port['label']}'.", node_id=node_id)
        if definition["kind"] == "mechanics_quantity_arrow" and sum(len(incoming.get((node_id, key), [])) for key in QUANTITY_LABELS) != 1:
            issue("physics.quantity_input", "Connect exactly one force, velocity, acceleration, momentum, or impulse to Physical Quantity Arrow.", node_id=node_id)
        if definition["kind"] in {"mechanics_net_force", "mechanics_force_diagram"} and len(incoming.get((node_id, "forces"), [])) > 12:
            issue("physics.force_count", "Connect at most twelve forces to this block.", node_id=node_id)

        if definition["kind"] in NETWORK_OPERATION_KINDS and node_id not in invalid_parameters:
            source_ids = incoming.get((node_id, "graph"), [])
            if len(source_ids) == 1:
                topology = normalized[source_ids[0]].get("__network_topology__")
                if topology is not None:
                    try:
                        values = normalized[node_id]
                        values["__network_selection__"] = resolve_network_operation(definition["kind"], values, topology)
                    except ValueError as error:
                        issue("parameter.invalid", str(error), node_id=node_id)

        if definition["kind"] in ALGEBRA_INPUT_KINDS:
            sources = {}
            for port in definition["inputs"]:
                if port["type"] not in {"algebra_vector", "algebra_matrix"}:
                    continue
                source_ids = incoming.get((node_id, port["id"]), [])
                if len(source_ids) == 1 and source_ids[0] not in invalid_parameters:
                    sources[port["id"]] = normalized[source_ids[0]]
            if message := algebra_input_error(definition["kind"], sources):
                issue("parameter.invalid", message, node_id=node_id)

        if definition["kind"] in {"three_d_tangent_plane", "three_d_surface_mesh"} and node_id not in invalid_parameters:
            surface_ids = incoming.get((node_id, "surface"), [])
            if len(surface_ids) == 1 and surface_ids[0] not in invalid_parameters:
                surface_id = surface_ids[0]
                surface = normalized[surface_id]
                axis_ids = incoming.get((surface_id, "axes"), [])
                if len(axis_ids) == 1:
                    normalized[node_id]["__surface_source__"] = (axis_ids[0], surface)
                if definition["kind"] == "three_d_tangent_plane":
                    x, y = normalized[node_id]["point"]
                    margin = 0.001
                    if not (surface["x_min"] + margin < x < surface["x_max"] - margin and
                            surface["y_min"] + margin < y < surface["y_max"] - margin):
                        issue("parameter.invalid", "Choose an interior point on the connected height surface.", node_id=node_id)

        if definition["kind"] in {"text_boxed_term", "text_highlight_term", "text_select_tex_part"} and node_id not in invalid_parameters:
            source_ids = incoming.get((node_id, "equation"), [])
            for source_id in source_ids:
                source_definition = definitions.get(source_id)
                if source_definition and source_definition["kind"] == "math_terms" and source_id not in invalid_parameters:
                    term_count = len(normalized[source_id]["terms"])
                    if normalized[node_id]["term_index"] >= term_count:
                        issue("edge.invalid_term_index",
                              f"Selected term index {normalized[node_id]['term_index']} is outside the connected equation's {term_count} terms.",
                              edge_id=next((edge.id for edge in graph.edges if edge.target == node_id and edge.target_handle == "equation" and edge.source == source_id), None))
        if definition["kind"] == "plot_number_line_point":
            for source_id in incoming.get((node_id, "line"), []):
                source_definition = definitions.get(source_id)
                if source_definition and source_definition["kind"] == "plot_number_line" and source_id not in invalid_parameters:
                    line_values = normalized[source_id]
                    value = normalized[node_id]["value"]
                    if _finite_number(value) and (value < line_values["minimum"] or value > line_values["maximum"]):
                        issue("edge.value_out_of_range", "The selected point must lie within the connected number line range.",
                              edge_id=next((edge.id for edge in graph.edges if edge.target == node_id and edge.target_handle == "line" and edge.source == source_id), None))

    scene_nodes = {node_id: definition for node_id, definition in definitions.items()
                   if definition["executionBehavior"] == "scene"}
    if scene_nodes:
        scene_roots = [node_id for node_id, definition in scene_nodes.items()
                       if definition["kind"] == "scene_create"]
        if len(scene_roots) != 1:
            issue("scene.root", "A scene configuration chain must contain exactly one Create Scene node.")
        else:
            root_id = scene_roots[0]
            scene_kinds = [definition["kind"] for definition in scene_nodes.values()
                           if definition["kind"] != "scene_create"]
            repeated_kinds = sorted({kind for kind in scene_kinds if scene_kinds.count(kind) > 1})
            for kind in repeated_kinds:
                name = next(definition["name"] for definition in scene_nodes.values() if definition["kind"] == kind)
                issue("scene.duplicate_setting", f"A scene chain can contain only one '{name}' setting.")

            scene_successor: dict[str, str] = {}
            scene_outgoing: dict[str, list[str]] = {node_id: [] for node_id in scene_nodes}
            for edge in graph.edges:
                if edge.source in scene_nodes and edge.target in scene_nodes:
                    if edge.source_handle == "scene" and edge.target_handle == "scene":
                        scene_outgoing[edge.source].append(edge.target)
                        scene_successor[edge.source] = edge.target
            for node_id, targets in scene_outgoing.items():
                if len(targets) > 1:
                    issue("scene.branch", "Scene settings must form one ordered chain; a scene node cannot branch to multiple settings.", node_id=node_id)
            reached: set[str] = set()
            current = root_id
            while current not in reached:
                reached.add(current)
                next_node = scene_successor.get(current)
                if next_node is None:
                    break
                current = next_node
            if reached != set(scene_nodes):
                issue("scene.disconnected", "Every scene setting must be connected in order to the Create Scene node.")

    # Kahn traversal catches dependency cycles independently of node order.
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
                    issue("group.shared_object", "Overlapping actions in a group must animate different objects or trackers. Use Succession to play them in order.", node_id=group_id)
                    break
                affected.update(objects)

    if len({event.id for event in timeline}) != len(timeline):
        issue("timeline.duplicate_id", "Timeline event IDs must be unique.")
    event_by_node: dict[str, list[TimelineEvent]] = {}
    for event in timeline:
        node = by_id.get(event.node_id)
        if node is None:
            issue("timeline.missing_node", "Timeline event references a node that does not exist.", node_id=event.node_id)
            continue
        definition = definitions.get(node.id)
        if definition is None:
            continue
        if definition["executionBehavior"] != "animation":
            issue("timeline.not_animation", "Only blocks with animation behavior can be placed on the timeline.", node_id=node.id)
        if node.id in child_group:
            issue("timeline.grouped_child", "This action is timed by its animation group. Schedule the group only.", node_id=node.id)
        if node.component_id == "animation.move_along_path" and event.easing != "linear":
            path_edge = next((edge for edge in graph.edges if edge.target == node.id and edge.target_handle == "path"), None)
            path_node = by_id.get(path_edge.source) if path_edge else None
            if path_node and path_node.component_id in {
                "physics.projectile_path", "physics.kinematic_path", "physics.oscillation_path", "physics.spring_path",
            }:
                issue("timeline.physics_easing", "Analytic physics paths use physical time; timeline easing must stay linear to preserve their motion model.", node_id=node.id)
        event_by_node.setdefault(node.id, []).append(event)
    for node_id, definition in definitions.items():
        if definition["executionBehavior"] == "animation" and node_id not in event_by_node and node_id not in child_group:
            issue("timeline.missing_event", f"{definition['name']} needs a timeline event.", node_id=node_id)
        if len(event_by_node.get(node_id, [])) > 1:
            issue("timeline.duplicate_event", "An animation node can appear only once on the timeline.", node_id=node_id)

    grouped_animations: dict[str, str] = {}
    repeated_animations: set[str] = set()
    for control_id, definition in definitions.items():
        kind = definition["kind"]
        if kind not in {"control_sequence", "control_parallel", "control_repeat"}:
            continue
        handle = {"control_sequence": "steps", "control_parallel": "animations", "control_repeat": "animation"}[kind]
        sources = [edge.source for edge in graph.edges if edge.target == control_id and edge.target_handle == handle]
        if any(source_id in child_group for source_id in sources):
            issue("control.grouped_child", "Connect the scheduled animation group to this control instead of a child action.", node_id=control_id)
        if len(sources) != len(set(sources)):
            issue("control.duplicate_animation", f"{definition['name']} cannot reference the same animation more than once.", node_id=control_id)

        if kind in {"control_sequence", "control_parallel"}:
            if len(sources) < 2:
                issue("control.minimum_animations", f"{definition['name']} needs at least two connected animation events.", node_id=control_id)
            for source_id in sources:
                source_definition = definitions.get(source_id)
                if source_definition is None or source_definition["executionBehavior"] != "animation":
                    issue("control.invalid_source", f"{definition['name']} accepts scheduled animation or delay nodes only.", node_id=control_id)
                    continue
                previous_group = grouped_animations.get(source_id)
                if previous_group and previous_group != kind:
                    issue("control.conflicting_schedule", "An animation cannot belong to both a Sequence and Parallel control block.", node_id=control_id)
                grouped_animations[source_id] = kind
            source_events = [event_by_node[source_id][0] for source_id in sources if event_by_node.get(source_id)]
            if kind == "control_sequence":
                for previous, current in zip(source_events, source_events[1:]):
                    if current.start < previous.start + previous.duration:
                        issue("control.sequence_order", "Sequence inputs must follow their timeline order without overlap.", node_id=control_id)
                        break
            elif source_events and any(item.start != source_events[0].start for item in source_events[1:]):
                issue("control.parallel_start", "All Parallel inputs must share the same timeline start time.", node_id=control_id)
        else:
            if len(sources) == 1:
                source_id = sources[0]
                source_definition = definitions.get(source_id)
                if source_definition is None or source_definition["executionBehavior"] != "animation":
                    issue("control.repeat_source", "Repeat can wrap a scheduled animation node only.", node_id=control_id)
                elif source_definition["kind"] not in REPEATABLE_ANIMATION_KINDS:
                    issue("control.repeat_unsupported", "Repeat supports transient emphasis animations: Indicate, Wiggle, Flash, and Circumscribe.", node_id=control_id)
                elif source_id in repeated_animations:
                    issue("control.repeat_duplicate", "An animation can be wrapped by only one Repeat block.", node_id=control_id)
                else:
                    repeated_animations.add(source_id)

    events = sorted(timeline, key=lambda item: (item.start, item.id))
    for index, event in enumerate(events):
        for later in events[index + 1:]:
            if later.start >= event.start + event.duration:
                break
            if later.start != event.start:
                issue("timeline.partial_overlap", "Overlapping events must share the same start time; other overlapping schedules are not supported yet.", node_id=later.node_id)
                break

    starts: dict[float, list[TimelineEvent]] = {}
    for event in events:
        starts.setdefault(event.start, []).append(event)
    for peers in starts.values():
        kinds = {item.node_id: definitions.get(item.node_id, {}).get("kind") for item in peers}
        moving = [item for item in peers if kinds[item.node_id] in {"camera_move", "camera_ambient_rotation"}]
        orientations = [item for item in peers if kinds[item.node_id] == "camera_set_orientation"]
        if len(orientations) > 1:
            issue("timeline.camera_conflict", "Set the camera orientation only once at a timeline position.", node_id=orientations[1].node_id)
        if len(moving) > 1:
            issue("timeline.camera_conflict", "Schedule only one camera move or ambient rotation at a time.", node_id=moving[1].node_id)
        elif moving and kinds[moving[0].node_id] == "camera_move":
            camera = moving[0]
            immediate = {"camera_set_orientation", "camera_fixed_in_frame", "camera_fixed_orientation", "wait"}
            if any(item is not camera and kinds[item.node_id] not in immediate and
                   (item.duration != camera.duration or item.easing != camera.easing) for item in peers):
                issue("timeline.camera_timing", "Animations that play with a camera move must share its duration and easing.", node_id=camera.node_id)
        elif moving and any(item.duration > moving[0].duration for item in peers):
            issue("timeline.camera_timing", "Extend ambient rotation to cover the other events starting at the same time.", node_id=moving[0].node_id)

    return ValidationOutcome(issues=issues, parameters=normalized)
