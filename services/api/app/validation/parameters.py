"""Parameter schema checking, TeX normalization, and per-node parameter invariants."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from ..catalog.network import NETWORK_SOURCE_KINDS, build_network_topology
from ..catalog.statistics import statistics_parameter_error
from ..catalog.three_d import three_d_parameter_error
from ..formula_tex import brace_error, formula_error, normalize_formula
from ..registry import COMPONENT_BY_ID
from ..schemas import NodeGraph
from ..verification.safe_expression import InvalidExpression
from ..verification.safe_expression import finite_number as _finite_number
from ..verification.written_formula import read_formula

_HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")
_EXPRESSION_VARS: dict[str, set[str]] = {
    "expression": {"x"},
    "expression2d": {"x", "y"},
    "expression_theta": {"theta"},
    "expression_t": {"t"},
    "expression_uv": {"u", "v"},
    "expression_z": {"z"},
    "expression_xt": {"x", "t"},
    "expression_ab": {"a", "b"},
}
_RANGE_PAIRS: tuple[tuple[str, str], ...] = (
    ("x_min", "x_max"),
    ("y_min", "y_max"),
    ("z_min", "z_max"),
    ("left", "right"),
    ("bottom", "top"),
    ("t_min", "t_max"),
    ("theta_min", "theta_max"),
    ("u_min", "u_max"),
    ("v_min", "v_max"),
    ("minimum", "maximum"),
    ("minimum_index", "maximum_index"),
)


def _check_number(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    kind = spec["type"]
    if not _finite_number(value):
        return f"'{name}' must be a finite {kind}."
    if kind == "integer" and int(value) != value:
        return f"'{name}' must be an integer."
    if "min" in spec and value < spec["min"]:
        return f"'{name}' must be at least {spec['min']}."
    if "max" in spec and value > spec["max"]:
        return f"'{name}' must be at most {spec['max']}."
    return None


def _check_color(name: str, value: Any, _spec: dict[str, Any]) -> str | None:
    if not isinstance(value, str) or _HEX_COLOR_RE.fullmatch(value) is None:
        return f"'{name}' must be a six-digit hex color such as #58a6ff."
    return None


def _check_text(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return f"'{name}' must be non-empty text."
    if len(value) > spec.get("max_length", 1000):
        return f"'{name}' exceeds {spec['max_length']} characters."
    if spec.get("tex"):
        return formula_error(value)
    return None


def _check_text_list(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if not isinstance(value, list) or not spec.get("min_items", 0) <= len(value) <= spec.get("max_items", 100):
        return f"'{name}' must contain between {spec.get('min_items')} and {spec.get('max_items')} text items."
    if any(not isinstance(item, str) or not item.strip() or len(item) > spec.get("max_length", 120) for item in value):
        return f"Every item in '{name}' must be non-empty text within {spec.get('max_length', 120)} characters."
    if spec.get("tex"):
        # Terms are joined into one formula, so a brace may open in one term and close in a later one.
        return next(filter(None, (formula_error(item, balanced=False) for item in value)), None) or brace_error(" ".join(value))
    return None


def _check_number_list(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if not isinstance(value, list) or not spec.get("min_items", 0) <= len(value) <= spec.get("max_items", 100):
        return f"'{name}' must contain between {spec.get('min_items')} and {spec.get('max_items')} numbers."
    if any(not _finite_number(item) for item in value):
        return f"Every item in '{name}' must be a finite number."
    if "min_value" in spec and any(item < spec["min_value"] for item in value):
        return f"Every item in '{name}' must be at least {spec['min_value']}."
    if "max_value" in spec and any(item > spec["max_value"] for item in value):
        return f"Every item in '{name}' must be at most {spec['max_value']}."
    return None


def _check_color_list(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if not isinstance(value, list) or not spec.get("min_items", 0) <= len(value) <= spec.get("max_items", 100):
        return f"'{name}' must contain between {spec.get('min_items')} and {spec.get('max_items')} colors."
    if any(not isinstance(item, str) or _HEX_COLOR_RE.fullmatch(item) is None for item in value):
        return f"Every item in '{name}' must be a six-digit hex color such as #58a6ff."
    return None


def _check_text_matrix(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if not isinstance(value, list) or not spec.get("min_rows", 1) <= len(value) <= spec.get("max_rows", 20):
        return f"'{name}' has an unsupported number of rows."
    if any(not isinstance(row, list) or not row for row in value):
        return f"'{name}' must be a rectangular table of text."
    width = len(value[0])
    if any(len(row) != width for row in value) or not spec.get("min_cols", 1) <= width <= spec.get("max_cols", 20):
        return f"'{name}' must be rectangular and have a supported number of columns."
    if any(
        not isinstance(cell, str) or not cell.strip() or len(cell) > spec.get("max_length", 120)
        for row in value
        for cell in row
    ):
        return f"Every cell in '{name}' must be non-empty text within {spec.get('max_length', 120)} characters."
    if spec.get("tex"):
        return next(filter(None, (formula_error(cell) for row in value for cell in row)), None)
    return None


def _check_enum(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if value not in spec.get("options", []):
        return f"'{name}' must be one of: {', '.join(spec.get('options', []))}."
    return None


def _check_boolean(name: str, value: Any, _spec: dict[str, Any]) -> str | None:
    if not isinstance(value, bool):
        return f"'{name}' must be true or false."
    return None


def _check_vector(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    size = 2 if spec["type"] == "vector" else 3
    if not isinstance(value, list) or len(value) != size or not all(_finite_number(item) for item in value):
        return f"'{name}' must contain exactly {'two' if size == 2 else 'three'} finite numbers."
    if "min_value" in spec and any(item < spec["min_value"] for item in value):
        return f"Every coordinate in '{name}' must be at least {spec['min_value']}."
    if "max_value" in spec and any(item > spec["max_value"] for item in value):
        return f"Every coordinate in '{name}' must be at most {spec['max_value']}."
    return None


def _check_vector_list(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if not isinstance(value, list) or not spec.get("min_items", 0) <= len(value) <= spec.get("max_items", 100):
        return f"'{name}' must contain between {spec.get('min_items')} and {spec.get('max_items')} points."
    if any(not isinstance(point, list) or len(point) != 2 or not all(_finite_number(axis) for axis in point) for point in value):
        return f"Every point in '{name}' must contain two finite numbers."
    return None


def _check_matrix(name: str, value: Any, spec: dict[str, Any]) -> str | None:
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
    return None


def _check_expression(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if not isinstance(value, str) or len(value) > spec.get("max_length", 120):
        return f"'{name}' must be a short expression string."
    variables = _EXPRESSION_VARS.get(spec["type"], {"x"})
    try:
        read_formula(value, variables)
    except InvalidExpression as error:
        return str(error)
    return None


def _check_formula(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > spec.get("max_length", 120):
        return f"'{name}' must be a non-empty formula within {spec.get('max_length', 120)} characters."
    return formula_error(value)


_PARAM_CHECKERS: dict[str, Callable[[str, Any, dict[str, Any]], str | None]] = {
    "number": _check_number,
    "integer": _check_number,
    "color": _check_color,
    "text": _check_text,
    "text_list": _check_text_list,
    "number_list": _check_number_list,
    "color_list": _check_color_list,
    "text_matrix": _check_text_matrix,
    "enum": _check_enum,
    "boolean": _check_boolean,
    "vector": _check_vector,
    "vector3": _check_vector,
    "vector_list": _check_vector_list,
    "matrix": _check_matrix,
    "formula": _check_formula,
    **{expr_kind: _check_expression for expr_kind in _EXPRESSION_VARS},
}


def _check_parameter(name: str, value: Any, spec: dict[str, Any]) -> str | None:
    checker = _PARAM_CHECKERS.get(spec["type"])
    return checker(name, value, spec) if checker is not None else None


def _normalize_parameter(value: Any, spec: dict[str, Any]) -> Any:
    """Spell a function of x (2x, x^2) for the restricted grammar; one that cannot be read stays as it is for its check."""
    if spec["type"] not in _EXPRESSION_VARS or not isinstance(value, str):
        return _normalize_tex(value, spec)
    try:
        return read_formula(value, _EXPRESSION_VARS[spec["type"]])
    except InvalidExpression:
        return value


def _normalize_tex(value: Any, spec: dict[str, Any]) -> Any:
    """Rewrite Unicode math in parameters rendered as TeX; other values are returned unchanged."""
    if spec["type"] != "formula" and not spec.get("tex"):
        return value
    if isinstance(value, str):
        return normalize_formula(value)
    if isinstance(value, list):
        return [_normalize_tex(item, spec) for item in value]
    return value


def validate_node_parameters(
    graph: NodeGraph,
    issue: Callable[..., None],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], set[str]]:
    """Resolve component definitions and validate/normalize each node's parameters."""
    definitions: dict[str, dict[str, Any]] = {}
    normalized: dict[str, dict[str, Any]] = {}
    invalid_parameters: set[str] = set()

    for node in graph.nodes:
        definition = COMPONENT_BY_ID.get(node.component_id)
        if definition is None:
            issue("component.unknown", f"Unknown component '{node.component_id}'.", node_id=node.id)
            continue
        definitions[node.id] = definition
        parameter_specs = definition["parameters"]
        for name in sorted(set(node.parameters) - set(parameter_specs)):
            issue("parameter.unknown", f"'{name}' is not a parameter of {definition['name']}.", node_id=node.id, parameters=(name,))
        values = {name: spec["default"] for name, spec in parameter_specs.items()}
        values.update(
            (name, _normalize_parameter(value, parameter_specs[name]))
            for name, value in node.parameters.items()
            if name in parameter_specs
        )
        normalized[node.id] = values
        invalid_value = False
        for name, spec in parameter_specs.items():
            message = _check_parameter(name, values[name], spec)
            if message:
                invalid_value = True
                invalid_parameters.add(node.id)
                issue("parameter.invalid", message, node_id=node.id, parameters=(name,))
        if invalid_value:
            continue
        _validate_node_cross_parameters(node.id, definition["kind"], values, issue)

    return definitions, normalized, invalid_parameters


def _validate_node_cross_parameters(
    node_id: str,
    kind: str,
    values: dict[str, Any],
    issue: Callable[..., None],
) -> None:
    if message := statistics_parameter_error(kind, values):
        issue("parameter.invalid", message, node_id=node_id)
    if message := three_d_parameter_error(kind, values):
        issue("parameter.invalid", message, node_id=node_id)
    if kind in NETWORK_SOURCE_KINDS:
        try:
            values["__network_topology__"] = build_network_topology(kind, values)
        except ValueError as error:
            issue("parameter.invalid", str(error), node_id=node_id)
    if kind in {"star", "annulus", "annular_sector"} and values["inner_radius"] >= values["outer_radius"]:
        issue(
            "parameter.invalid",
            "'inner_radius' must be smaller than 'outer_radius'.",
            node_id=node_id,
            parameters=("inner_radius", "outer_radius"),
        )
    if kind == "secant_line" and values["alpha_start"] >= values["alpha_end"]:
        issue(
            "parameter.invalid",
            "'alpha_start' must be smaller than 'alpha_end'.",
            node_id=node_id,
            parameters=("alpha_start", "alpha_end"),
        )
    if kind == "projectile_path" and values["gravity"] <= 0:
        issue(
            "parameter.invalid",
            "Gravity must be greater than zero for a projectile trajectory.",
            node_id=node_id,
            parameters=("gravity",),
        )
    if kind == "matrix_entry_label":
        entries = values["entries"]
        if (
            isinstance(entries, list)
            and entries
            and isinstance(values["row"], int)
            and not isinstance(values["row"], bool)
            and isinstance(values["column"], int)
            and not isinstance(values["column"], bool)
            and (values["row"] >= len(entries) or values["column"] >= (len(entries[0]) if entries and entries[0] else 0))
        ):
            issue(
                "parameter.invalid",
                "The selected matrix row and column must identify an existing entry.",
                node_id=node_id,
                parameters=("row", "column"),
            )
    if kind == "number_line_labels":
        if values["minimum"] < values["maximum"] and any(
            _finite_number(value) and (value < values["minimum"] or value > values["maximum"])
            for value in values["values"]
        ):
            issue("parameter.invalid", "Every label value must fall within the number line range.", node_id=node_id, parameters=("values",))
    if kind == "text_legend" and isinstance(values["labels"], list) and isinstance(values["colors"], list) and len(values["labels"]) != len(values["colors"]):
        issue("parameter.invalid", "A color is required for each legend label.", node_id=node_id, parameters=("labels", "colors"))
    if kind == "plot_bar_plot" and isinstance(values["values"], list) and isinstance(values["labels"], list) and len(values["values"]) != len(values["labels"]):
        issue("parameter.invalid", "Each bar value needs one matching label.", node_id=node_id, parameters=("values", "labels"))
    for lower, upper in _RANGE_PAIRS:
        if lower in values and upper in values and _finite_number(values[lower]) and _finite_number(values[upper]) and values[lower] >= values[upper]:
            issue("parameter.invalid", f"'{lower}' must be smaller than '{upper}'.", node_id=node_id, parameters=(lower, upper))
