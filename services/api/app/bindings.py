"""Parameters that follow other blocks: `radius = 1 + 0.5*sin(t)`, with t the value of a tracker or a property of a block.

The block is built by the same code as always, with the expression where the number was. While the scene runs it is
rebuilt in place whenever its sources may have changed, together with the objects that are built from it."""
from __future__ import annotations

import ast
from collections.abc import Callable, Iterable, Mapping
from functools import cache, lru_cache
from typing import Any

from .registry import COMPONENT_BY_ID
from .schemas import NodeGraph, ParameterBinding
from .verification.safe_expression import SAFE_FUNCTIONS, InvalidExpression, parse_expression
from .verification.written_formula import read_formula

# Property -> (code of the ManimCE object, how Fast geometry reads it from the bounds left, bottom, right, top).
PROPERTIES: dict[str, tuple[str, Callable[[tuple[float, float, float, float]], float]]] = {
    "x": (".get_center()[0]", lambda box: (box[0] + box[2]) / 2),
    "y": (".get_center()[1]", lambda box: (box[1] + box[3]) / 2),
    "left": (".get_left()[0]", lambda box: box[0]),
    "right": (".get_right()[0]", lambda box: box[2]),
    "bottom": (".get_bottom()[1]", lambda box: box[1]),
    "top": (".get_top()[1]", lambda box: box[3]),
    "width": (".width", lambda box: box[2] - box[0]),
    "height": (".height", lambda box: box[3] - box[1]),
}

# Animations that leave the block's own shape and place to it, so that it can go on following afterwards.
SHOWING_KINDS = frozenset({
    "create", "write", "fade_in", "fade_out", "uncreate", "grow", "indicate", "circumscribe", "flash", "replacement_transform", "wait",
    "motion_draw_border_then_fill", "motion_grow_arrow", "motion_spin_in", "motion_shrink_to_center", "motion_focus_on",
    "motion_show_passing_flash", "camera_fixed_in_frame", "camera_fixed_orientation",
})

LIVE_PREAMBLE = r'''
def _within(value, low, high):
    value = float(value)
    return min(max(value, low), high)


def _live(build, sources, move=None):
    mobject = build()

    def follow(shown):
        for source in sources:
            source.update()
        if move is None:
            shown.become(build())
        else:
            move(shown)

    mobject.add_updater(follow)
    return mobject


def _as_built(mobject, _anchor):
    return mobject
'''

_POINT_KEYS = ("[0]", "[1]")
_COLORS = "#0b1d3f", "#1f5c2e"


def split_key(key: str) -> tuple[str, int | None]:
    """`start[1]` is the second coordinate of the parameter `start`."""
    return (key[:-3], int(key[-2])) if key.endswith(_POINT_KEYS) else (key, None)


def with_value(parameters: Mapping[str, Any], key: str, value: object) -> dict[str, Any]:
    name, index = split_key(key)
    if index is None:
        return {**parameters, name: value}
    point = list(parameters[name])
    point[index] = value
    return {**parameters, name: point}


def value_of(parameters: Mapping[str, Any], key: str) -> Any:
    name, index = split_key(key)
    return parameters[name] if index is None else parameters[name][index]


def limits(component: Mapping[str, Any], key: str) -> tuple[float, float]:
    spec = component["parameters"][split_key(key)[0]]
    low, high = spec.get("min"), spec.get("max")
    return float(low) if low is not None else -1000.0, float(high) if high is not None else 1000.0


def _stand_in(component: Mapping[str, Any], key: str, part: float) -> object:
    """A value that appears nowhere else in the code of the block, so that its places can be found."""
    if component["parameters"][split_key(key)[0]]["type"] == "color":
        return _COLORS[part > .5]
    low, high = limits(component, key)
    return max(low, -3.0) + (min(high, 7.0) - max(low, -3.0)) * part


def _code(kind: str, component_id: str, parameters: Mapping[str, Any], inputs: Mapping[str, Any]) -> str:
    from .compilation.emitters import _object_expression
    from .compilation.ir_models import ObjectIR

    return _object_expression(ObjectIR(node_id="it", component_id=component_id, kind=kind, parameters=dict(parameters), inputs=dict(inputs)), dict(inputs))


def _printed(value: object) -> str:
    return f"ManimColor({value!r})" if isinstance(value, str) else repr(float(value))  # type: ignore[arg-type]


@lru_cache(maxsize=1)
def all_bindable() -> dict[str, tuple[str, ...]]:
    return {component_id: _bindable(component) for component_id, component in COMPONENT_BY_ID.items()}


def _plain_code(component: Mapping[str, Any]) -> str:
    """The block's code with its default values, or nothing when it takes more than that to build one."""
    defaults = {name: spec["default"] for name, spec in component["parameters"].items()}
    inputs = {port["id"]: [f"{port['id']}1", f"{port['id']}2"] if port.get("multiple") else port["id"] for port in component["inputs"]}
    try:
        return _code(component["kind"], component["id"], defaults, inputs)
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, AttributeError):
        return ""


@cache
def follows_by_itself(component_id: str) -> bool:
    """Whether the block's own code already redraws it from its inputs on every frame."""
    code = _plain_code(COMPONENT_BY_ID[component_id])
    return "always_redraw" in code or "updater" in code


# Built from a graph by a helper that attaches itself to that graph, so it cannot be built again and again.
_ONCE_KINDS = frozenset({"plot_tangent_at_x"})


def _bindable(component: Mapping[str, Any]) -> tuple[str, ...]:
    """The parameters whose value stands in the block's code as it is. Others decide what is built, or are worked with first."""
    if component["executionBehavior"] != "object" or all(port["type"] != "mobject" for port in component["outputs"]):
        return ()
    defaults = {name: spec["default"] for name, spec in component["parameters"].items()}
    inputs = {port["id"]: [f"{port['id']}1", f"{port['id']}2"] if port.get("multiple") else port["id"] for port in component["inputs"]}
    keys = [key for name, spec in component["parameters"].items() for key in (
        # Axes without room between their ends cannot be drawn, and an expression could bring them together.
        [] if "x_length" in defaults and name.endswith(("_min", "_max")) else [name] if spec["type"] in {"number", "color"} else [f"{name}{end}" for end in _POINT_KEYS] if spec["type"] == "vector" else [])]
    found = []
    for key in keys:
        shapes = set()
        for part in (.3719284650, .6180339887):
            value = _stand_in(component, key, part)
            try:
                code = _code(component["kind"], component["id"], with_value(defaults, key, value), inputs)
            except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, AttributeError):
                break
            if _printed(value) not in code or "always_redraw" in code or "updater" in code:
                break
            shapes.add(code.replace(_printed(value), "@"))
        else:
            if len(shapes) == 1:
                found.append(key)
    return tuple(found)


def check_binding(binding: ParameterBinding) -> ast.Expression:
    """Raises InvalidExpression for anything that is not plain arithmetic over the named sources."""
    clashing = SAFE_FUNCTIONS & set(binding.sources)
    if clashing:
        raise InvalidExpression(f"'{sorted(clashing)[0]}' is the name of a function. Choose another name.")
    return parse_expression(read_formula(binding.expression, set(binding.sources)), set(binding.sources))


def _source_code(variable: str, property_name: str) -> str:
    return f"{variable}.get_value()" if property_name == "value" else variable + PROPERTIES[property_name][0]


def binding_code(binding: ParameterBinding, component: Mapping[str, Any], key: str, variable: Callable[[str], str]) -> str:
    """The Python of a bound value. Its syntax tree was checked against the allowed grammar and is written out again here."""

    class Convert(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.AST:
            source = binding.sources.get(node.id)
            text = f"np.{node.id}" if source is None else _source_code(variable(source.node_id), source.property)
            return ast.parse(text, mode="eval").body

    value = ast.unparse(ast.fix_missing_locations(Convert().visit(check_binding(binding))))
    if component["parameters"][split_key(key)[0]]["type"] == "color":
        first, second = binding.colors or ("#ffffff", "#ffffff")
        return f"interpolate_color(ManimColor({first!r}), ManimColor({second!r}), _within({value}, 0.0, 1.0))"
    low, high = limits(component, key)
    return f"_within({value}, {low!r}, {high!r})"


# Blocks whose code ends by moving the finished object to x and y: it can be moved there again without a rebuild.
_MOVED_KINDS = frozenset({"text", "formula", "math_terms", "dot"})


def live_expression(obj: Any, variable: Callable[[str], str], finish: Callable[[str], str], sources: Iterable[str]) -> str:
    """`_live(...)` for an object with bindings, or for one that is built from such an object."""
    component = COMPONENT_BY_ID[obj.component_id]
    parameters, replacements = dict(obj.parameters), {}
    for index, (key, binding) in enumerate(sorted(obj.bindings.items())):
        value = _stand_in(component, key, .1234567 + .0891234 * index)
        parameters = with_value(parameters, key, value)
        replacements.setdefault(_printed(value), binding_code(binding, component, key, variable))
    code = _code(obj.kind, obj.component_id, parameters, obj.inputs)
    for stand_in, live in replacements.items():
        code = code.replace(stand_in, live)
    code = code.replace("_follow_until_shown(", "_as_built(")
    move = ""
    if obj.bindings and set(obj.bindings) <= {"x", "y"} and obj.kind in _MOVED_KINDS and obj.placement is None:
        x, y = (binding_code(obj.bindings[axis], component, axis, variable) if axis in obj.bindings else repr(float(obj.parameters[axis])) for axis in "xy")
        move = f", lambda shown: shown.move_to(np.array([{x}, {y}, 0.0]))"
    needed = "".join(f"{variable(source)}, " for source in sorted(set(sources)))
    return f"_live(lambda: {finish(code)}, ({needed}){move})"


def source_ids(bindings: Mapping[str, ParameterBinding]) -> set[str]:
    return {source.node_id for binding in bindings.values() for source in binding.sources.values()}


def check_bindings(
    graph: NodeGraph,
    definitions: Mapping[str, dict[str, Any]],
    incoming: Mapping[tuple[str, str], list[str]],
    adjacency: dict[str, list[str]],
    issue: Callable[..., None],
) -> None:
    """Every rule about bindings. Their sources join `adjacency`, so that a circle of blocks is found like one of wires."""
    bound = {node.id: node for node in graph.nodes if node.bindings and node.id in definitions}
    if not bound:
        return
    for node_id, node in bound.items():
        component = definitions[node_id]
        for key, binding in sorted((node.bindings or {}).items()):
            name, _ = split_key(key)
            if key not in all_bindable()[component["id"]]:
                issue("binding.parameter", f"{component['name']} cannot take '{key}' from an expression. Give it a value of its own.",
                      node_id=node_id, parameters=(name,) if name in component["parameters"] else ())
                continue
            is_color = component["parameters"][name]["type"] == "color"
            if is_color and binding.colors is None:
                issue("binding.colors", "Choose the two colors that the expression mixes.", node_id=node_id, parameters=(name,))
            try:
                check_binding(binding)
            except InvalidExpression as error:
                issue("binding.expression", str(error), node_id=node_id, parameters=(name,))
            for label, source in sorted(binding.sources.items()):
                if source.node_id not in definitions:
                    issue("binding.source", f"The block that '{label}' stands for is no longer in the scene. Choose another one.",
                          node_id=node_id, parameters=(name,))
                    continue
                types = {port["type"] for port in definitions[source.node_id]["outputs"]}
                if ("tracker" if source.property == "value" else "mobject") not in types:
                    issue("binding.source", f"{definitions[source.node_id]['name']} has no {source.property} that '{label}' could follow.",
                          node_id=node_id, parameters=(name,))
                    continue
                adjacency.setdefault(source.node_id, []).append(node_id)

    outputs = {node_id: {port["id"]: port["type"] for port in component["outputs"]} for node_id, component in definitions.items()}
    for edge in graph.edges:
        if edge.source in bound and edge.target in definitions and outputs[edge.source].get(edge.source_handle, "mobject") != "mobject":
            issue("binding.used_as_value", f"{definitions[edge.target]['name']} calculates with the values of {definitions[edge.source]['name']}, "
                  "so they cannot follow an expression.", node_id=edge.source, edge_id=edge.id)

    objects = {node_id for node_id, component in definitions.items() if component["executionBehavior"] == "object"}
    fed_by: dict[str, set[str]] = {}
    for (target, _), sources in incoming.items():
        if target in objects and not follows_by_itself(definitions[target]["id"]):
            fed_by.setdefault(target, set()).update(sources)
    live = live_objects(bound, fed_by)
    for node_id in sorted(live - set(bound)):
        if definitions[node_id]["kind"] in _ONCE_KINDS:
            issue("binding.cannot_follow", f"{definitions[node_id]['name']} is built once and cannot follow a block with expressions.", node_id=node_id)
    for (target, handle), sources in sorted(incoming.items()):
        animation = definitions.get(target)
        if animation is None or animation["executionBehavior"] != "animation" or handle != "object" or animation["kind"] in SHOWING_KINDS:
            continue
        for source in sources:
            if source in live:
                issue("binding.moved", f"{definitions[source]['name']} follows an expression, so it would jump back after {animation['name']}. "
                      "Animate the value it follows, or give it values of its own.", node_id=target)


def live_objects(bound: Iterable[str], fed_by: Mapping[str, Iterable[str]]) -> set[str]:
    """The blocks with bindings and every object that is built from one of them. `fed_by` names the inputs of the objects."""
    live = set(bound)
    changed = bool(live)
    while changed:
        more = {node_id for node_id, sources in fed_by.items() if node_id not in live and live & set(sources)}
        live |= more
        changed = bool(more)
    return live
