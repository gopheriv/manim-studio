"""Lowered compiler IR dataclasses, constants, identifier escaping, and expression helpers."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any

from ..catalog.animation_compiler import MOTION_INTRODUCERS, MOTION_TARGETS
from ..registry import COMPONENT_BY_ID
from ..schemas import ParameterBinding, Placement2D, SceneConfig


@dataclass(frozen=True)
class ObjectIR:
    node_id: str
    component_id: str
    kind: str
    parameters: dict[str, Any]
    inputs: dict[str, str | list[str]]
    placement: Placement2D | None = None
    bindings: dict[str, ParameterBinding] = field(default_factory=dict)


@dataclass(frozen=True)
class AnimationIR:
    node_id: str
    kind: str
    parameters: dict[str, Any]
    inputs: dict[str, str | list[str]]
    start: float
    duration: float
    easing: str
    repeat_count: int = 1
    children: tuple[AnimationIR, ...] = ()
    event_id: str | None = None
    property_disjoint: bool = False


@dataclass(frozen=True)
class SceneIR:
    config: SceneConfig
    objects: tuple[ObjectIR, ...]
    animations: tuple[AnimationIR, ...]
    scene_class: str
    project_id: str | None = None
    scene_id: str | None = None


EASING_RATE_FUNCTIONS = {
    "linear": "rate_functions.linear",
    "smooth": "rate_functions.smooth",
    "ease_in_sine": "rate_functions.ease_in_sine",
    "ease_out_sine": "rate_functions.ease_out_sine",
    "ease_in_out_sine": "rate_functions.ease_in_out_sine",
}

# Input ports that place a block in another object's coordinates: a plot on axes, a marker on a number line.
ANCHOR_CAPABILITIES = frozenset({
    "coordinate_system",
    "two_dimensional_axes",
    "three_dimensional_axes",
    "number_line",
    "polar_coordinate_system",
})
MOVE_KINDS = frozenset({"shift", "move_to", "move_along_path"})
INTRODUCER_KINDS = frozenset({
    "create",
    "write",
    "fade_in",
    "grow",
    "camera_fixed_in_frame",
    "camera_fixed_orientation",
}) | MOTION_INTRODUCERS
TARGET_KINDS = frozenset({"transform", "replacement_transform", "transform_matching_tex"}) | MOTION_TARGETS


def anchor_ports(component_id: str) -> tuple[str, ...]:
    """The input ports that place a block in another object's coordinates."""
    return tuple(
        port["id"]
        for port in COMPONENT_BY_ID[component_id].get("inputs", [])
        if ANCHOR_CAPABILITIES & set(port.get("requiresCapabilities") or ())
    )


def _expr_to_numpy(expression: str) -> str:
    tree = ast.parse(expression, mode="eval")

    class Convert(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.AST:
            if node.id in {"sin", "cos", "tan", "exp", "log", "sqrt", "abs"}:
                return ast.Attribute(value=ast.Name(id="np", ctx=ast.Load()), attr=node.id, ctx=ast.Load())
            return node

    return ast.unparse(ast.fix_missing_locations(Convert().visit(tree)))


def _expr_to_tracker(expression: str, x_expression: str) -> str:
    tree = ast.parse(expression, mode="eval")
    replacement = ast.parse(x_expression, mode="eval").body

    class Convert(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.AST:
            if node.id == "x":
                return ast.copy_location(replacement, node)
            if node.id in {"sin", "cos", "tan", "exp", "log", "sqrt", "abs"}:
                return ast.copy_location(
                    ast.Attribute(value=ast.Name(id="np", ctx=ast.Load()), attr=node.id, ctx=ast.Load()),
                    node,
                )
            return node

    return ast.unparse(ast.fix_missing_locations(Convert().visit(tree)))


def _var(node_id: str) -> str:
    # Keep ordinary generated IDs readable, and encode punctuation injectively.
    if node_id.isascii() and node_id.isalnum():
        return f"obj_{node_id}"
    encoded = "".join(
        char if char.isascii() and char.isalnum() else "_u_" if char == "_" else f"_x{ord(char):x}_"
        for char in node_id
    )
    return f"obj_{encoded}"


def _num(value: float | int) -> str:
    return repr(float(value))


def _vector(point: list[float] | tuple[float, float]) -> str:
    return f"np.array([{_num(point[0])}, {_num(point[1])}, 0.0])"


def _color(value: str) -> str:
    return f"ManimColor({value!r})"


def _input_id(inputs: dict[str, str | list[str]], key: str) -> str:
    value = inputs[key]
    return value[0] if isinstance(value, list) else value
