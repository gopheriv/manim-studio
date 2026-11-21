from __future__ import annotations

import ast
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import pairwise
from typing import Any

from .catalog.animation import ANIMATION_GROUP_KINDS
from .catalog.animation_compiler import MOTION_INTRODUCERS, MOTION_TARGETS, PROPERTY_ANIMATIONS, SEQUENCE_PREAMBLE, motion_expression
from .catalog.compiler import OBJECT_EMITTERS
from .catalog.emit import FOLLOW_PREAMBLE, FOLLOWING_KINDS
from .catalog.physics_compiler import PHYSICS_PREAMBLE
from .catalog.plotting_compiler import TANGENT_PREAMBLE
from .catalog.reactive_compiler import REACTIVE_PREAMBLE
from .ir import AnimationSceneIR, IRAnalysis, migrate_editor_scene, validate_imported_ir
from .registry import COMPONENT_BY_ID
from .render_identity import compiler_version
from .schemas import CompileResult, NodeGraph, SceneConfig, SourceMapEntry, TimelineEvent, ValidationIssue, preset_pixel_dimensions
from .telemetry import stage
from .temporal import event_end, timeline_windows


@dataclass(frozen=True)
class ObjectIR:
    node_id: str
    component_id: str
    kind: str
    parameters: dict[str, Any]
    inputs: dict[str, str | list[str]]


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
ANCHOR_CAPABILITIES = frozenset({"coordinate_system", "two_dimensional_axes", "three_dimensional_axes", "number_line",
                                 "polar_coordinate_system"})
MOVE_KINDS = frozenset({"shift", "move_to", "move_along_path"})
INTRODUCER_KINDS = frozenset({"create", "write", "fade_in", "grow", "camera_fixed_in_frame",
                              "camera_fixed_orientation"}) | MOTION_INTRODUCERS
TARGET_KINDS = frozenset({"transform", "replacement_transform", "transform_matching_tex"}) | MOTION_TARGETS


def anchor_ports(component_id: str) -> tuple[str, ...]:
    """The input ports that place a block in another object's coordinates."""
    return tuple(port["id"] for port in COMPONENT_BY_ID[component_id].get("inputs", [])
                 if ANCHOR_CAPABILITIES & set(port.get("requiresCapabilities") or ()))


def _initially_visible(leaves: list[AnimationIR]) -> list[str]:
    """Objects added when the scene starts: used by an animation but never introduced or only morphed into."""
    introduced: set[str] = set()
    consumed: set[str] = set()
    first_primary: dict[str, str] = {}
    for animation in leaves:
        if "object" in animation.inputs:
            first_primary.setdefault(_input_id(animation.inputs, "object"), animation.kind)
        if animation.kind in INTRODUCER_KINDS and "object" in animation.inputs:
            introduced.add(_input_id(animation.inputs, "object"))
        if animation.kind in TARGET_KINDS and "target" in animation.inputs:
            consumed.add(_input_id(animation.inputs, "target"))
            first_primary.setdefault(_input_id(animation.inputs, "target"), "@target")
        if animation.kind == "move_along_path" and "path" in animation.inputs:
            consumed.add(_input_id(animation.inputs, "path"))
    used_objects = {source for animation in leaves for value in animation.inputs.values()
                    for source in (value if isinstance(value, list) else [value])}
    return sorted((used_objects - introduced - consumed) |
                  {node_id for node_id, kind in first_primary.items() if kind not in INTRODUCER_KINDS | {"@target"}})


def follow_anchors(scene: SceneIR) -> dict[str, tuple[str, float]]:
    """Objects that follow their anchor until they are first used, mapped to (anchor, time of first use).

    A block drawn in another object's coordinates (a plot on axes) is built where that object is when the scene starts.
    If the anchor finishes a move before the block is first used, the block follows it there, unless the block was
    moved itself first: its author then placed it, and following as well would move it twice. Blocks shown from the
    start never follow. Every other scene compiles exactly as before.
    """
    timed: list[tuple[AnimationIR, float, float]] = []
    for top in scene.animations:
        end = top.start + top.duration * max(top.repeat_count, 1)
        timed += [(leaf, top.start, end) for leaf in _animation_tree((top,)) if not leaf.children]
    shown_at_start = set(_initially_visible([leaf for leaf, _, _ in timed]))
    first_use: dict[str, float] = {}
    own_move: dict[str, float] = {}
    move_ends: dict[str, list[float]] = {}
    for leaf, start, end in timed:
        for value in leaf.inputs.values():
            for source in (value if isinstance(value, list) else [value]):
                first_use[source] = min(first_use.get(source, start), start)
        if leaf.kind in MOVE_KINDS and "object" in leaf.inputs:
            subject = _input_id(leaf.inputs, "object")
            own_move[subject] = min(own_move.get(subject, start), start)
            move_ends.setdefault(subject, []).append(end)
    followers: dict[str, tuple[str, float]] = {}
    for obj in scene.objects:
        appear = first_use.get(obj.node_id)
        if obj.kind in FOLLOWING_KINDS or appear is None or obj.node_id in shown_at_start:
            continue
        if obj.node_id in own_move and own_move[obj.node_id] <= appear:
            continue
        for port in anchor_ports(obj.component_id):
            anchor = obj.inputs.get(port)
            if isinstance(anchor, str) and any(end <= appear for end in move_ends.get(anchor, ())):
                followers[obj.node_id] = (anchor, appear)
                break
    return followers


def _topological_nodes(ir: AnimationSceneIR) -> list[str]:
    by_id = {node.id: node for node in ir.nodes}
    incoming: dict[str, int] = {node_id: 0 for node_id in by_id}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in by_id}
    for edge in ir.connections:
        incoming[edge.target.node_id] += 1
        outgoing[edge.source.node_id].append(edge.target.node_id)
    ready = sorted(node_id for node_id, count in incoming.items() if count == 0)
    ordered: list[str] = []
    while ready:
        node_id = ready.pop(0)
        ordered.append(node_id)
        for target in sorted(outgoing[node_id]):
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(target)
                ready.sort()
    return ordered


def _lower_scene(ir: AnimationSceneIR, parameters: dict[str, dict[str, Any]]) -> SceneIR:
    by_id = {node.id: node for node in ir.nodes}
    incoming: dict[str, dict[str, str | list[str]]] = {}
    for edge in ir.connections:
        handle, source = edge.target.handle, edge.source.node_id
        target_inputs = incoming.setdefault(edge.target.node_id, {})
        if handle in target_inputs:
            current = target_inputs[handle]
            target_inputs[handle] = (current if isinstance(current, list) else [current]) + [source]
        else:
            target_inputs[handle] = source

    repeat_counts: dict[str, int] = {}
    for node_id, node in by_id.items():
        definition = COMPONENT_BY_ID.get(node.component_id)
        if definition and definition["kind"] == "control_repeat":
            source_id = incoming.get(node_id, {}).get("animation")
            if isinstance(source_id, str):
                repeat_counts[source_id] = parameters[node_id]["count"]

    object_nodes: list[ObjectIR] = []
    animation_nodes: dict[str, AnimationIR] = {}
    scheduled = {entry.node_id: entry for entry in ir.events}
    scene_values = ir.config.model_dump(by_alias=False)
    for node_id in _topological_nodes(ir):
        node = by_id[node_id]
        definition = COMPONENT_BY_ID[node.component_id]
        kind = definition["kind"]
        behavior = node.behavior
        if behavior == "scene":
            values = parameters[node_id]
            if kind == "scene_configure_camera":
                scene_values["frame_width"] = values["frame_width"]
                scene_values["frame_height"] = values["frame_height"]
            elif kind == "scene_set_background":
                scene_values["background"] = values["background"]
            elif kind == "scene_configure_resolution":
                scene_values["pixel_width"] = values["pixel_width"]
                scene_values["pixel_height"] = values["pixel_height"]
            elif kind == "scene_set_frame_rate":
                scene_values["frame_rate"] = values["frame_rate"]
        elif behavior == "animation":
            event = scheduled.get(node_id)
            inputs = incoming.get(node_id, {})
            steps = inputs.get("steps", []) if kind in ANIMATION_GROUP_KINDS else []
            if isinstance(steps, str):
                steps = [steps]
            animation_nodes[node_id] = AnimationIR(node_id=node_id, kind=kind,
                parameters=parameters[node_id], inputs=inputs,
                start=event.start if event else 0.0, duration=event.duration if event else 1.0,
                easing=event.easing if event else "linear", repeat_count=repeat_counts.get(node_id, 1),
                children=tuple(animation_nodes[child] for child in steps), event_id=event.id if event else None,
                property_disjoint=bool(event and event.composition_policy == "property_disjoint"))
        elif behavior == "control":
            continue
        else:
            object_nodes.append(ObjectIR(node_id=node_id, component_id=node.component_id, kind=kind,
                parameters=parameters[node_id], inputs=incoming.get(node_id, {})))
    animations = tuple(sorted((animation_nodes[key] for key in scheduled), key=lambda event: (event.start, event.node_id)))
    validated_scene_config = SceneConfig.model_validate({
        "background": scene_values["background"],
        "quality": scene_values["quality"],
        "frameRate": scene_values["frame_rate"],
        "frameWidth": scene_values["frame_width"],
        "frameHeight": scene_values["frame_height"],
        "pixelWidth": scene_values["pixel_width"],
        "pixelHeight": scene_values["pixel_height"],
    })
    return SceneIR(config=validated_scene_config, objects=tuple(object_nodes), animations=animations,
                   scene_class=ir.backend.scene_class, project_id=ir.project_id, scene_id=ir.scene_id)


def lower_scene(ir: AnimationSceneIR) -> SceneIR:
    """Lower a validated IR; its node parameters are already normalized."""
    return _lower_scene(ir, {node.id: dict(node.parameters) for node in ir.nodes})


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
                return ast.copy_location(ast.Attribute(value=ast.Name(id="np", ctx=ast.Load()),
                                                       attr=node.id, ctx=ast.Load()), node)
            return node

    return ast.unparse(ast.fix_missing_locations(Convert().visit(tree)))


def _var(node_id: str) -> str:
    # Keep ordinary generated IDs readable, and encode punctuation injectively.
    # React Flow IDs commonly contain hyphens, which cannot appear in Python
    # identifiers. Escaping underscores as well makes encoded IDs unambiguous.
    if node_id.isascii() and node_id.isalnum():
        return f"obj_{node_id}"
    encoded = "".join(
        char if char.isascii() and char.isalnum()
        else "_u_" if char == "_"
        else f"_x{ord(char):x}_"
        for char in node_id
    )
    return f"obj_{encoded}"


def _num(value: float | int) -> str:
    return repr(float(value))


def _vector(point: list[float] | tuple[float, float]) -> str:
    return f"np.array([{_num(point[0])}, {_num(point[1])}, 0.0])"


def _projectile_flight_time(parameters: dict[str, Any]) -> str:
    speed = _num(parameters["speed"])
    angle = f"{_num(parameters['angle_degrees'])} * DEGREES"
    gravity = _num(parameters["gravity"])
    height = _num(parameters["initial_height"])
    vertical_speed = f"({speed} * np.sin({angle}))"
    return f"(({vertical_speed} + np.sqrt({vertical_speed}**2 + 2 * {gravity} * {height})) / {gravity})"


def _analytic_path_position(kind: str, parameters: dict[str, Any], physical_time: str,
                            inputs: dict[str, str | list[str]] | None = None) -> tuple[str, str]:
    inputs = inputs or {}
    if kind == "projectile_path":
        speed = _num(parameters["speed"])
        angle = f"{_num(parameters['angle_degrees'])} * DEGREES"
        gravity = _num(parameters["gravity"])
        height = _num(parameters["initial_height"])
        x = f"({speed} * np.cos({angle}) * {physical_time})"
        y = f"({height} + {speed} * np.sin({angle}) * {physical_time} - 0.5 * {gravity} * {physical_time}**2)"
        return x, y
    if kind == "kinematic_path":
        def axis_value(input_name: str, fallback_name: str, axis: int) -> str:
            source_id = inputs.get(input_name)
            if isinstance(source_id, list):
                source_id = source_id[0] if source_id else None
            return f"{_var(source_id)}[{axis}]" if source_id else _num(parameters[fallback_name])

        x = (f"({axis_value('position', 'x0', 0)} + {axis_value('velocity', 'vx', 0)} * {physical_time} "
             f"+ 0.5 * {axis_value('acceleration', 'ax', 0)} * {physical_time}**2)")
        y = (f"({axis_value('position', 'y0', 1)} + {axis_value('velocity', 'vy', 1)} * {physical_time} "
             f"+ 0.5 * {axis_value('acceleration', 'ay', 1)} * {physical_time}**2)")
        return x, y
    if kind == "oscillation_path":
        phase = f"(2 * PI * {_num(parameters['frequency'])} * {physical_time} + {_num(parameters['phase'])})"
        x = f"({_num(parameters['center_x'])} + {_num(parameters['amplitude'])} * np.cos({phase}))"
        return x, _num(parameters["center_y"])
    if kind == "spring_path":
        omega = f"np.sqrt({_num(parameters['spring_constant'])} / {_var(_input_id(inputs, 'mass'))})"
        x = (f"({_num(parameters['center_x'])} + {_num(parameters['displacement'])} * np.cos({omega} * {physical_time}) "
             f"+ ({_num(parameters['initial_velocity'])} / {omega}) * np.sin({omega} * {physical_time}))")
        return x, _num(parameters["center_y"])
    raise ValueError(f"No analytic motion equation for path kind '{kind}'.")


def _color(value: str) -> str:
    return f"ManimColor({value!r})"


def _input_id(inputs: dict[str, str | list[str]], key: str) -> str:
    value = inputs[key]
    return value[0] if isinstance(value, list) else value


def _object_expression(obj: ObjectIR, inputs: dict[str, str | list[str]]) -> str:
    p = obj.parameters
    emitter = OBJECT_EMITTERS.get(obj.kind)
    if emitter:
        return emitter(p, inputs)
    color = _color(p["color"]) if "color" in p else None
    color_arg = f", color={color}" if color else ""
    kind = obj.kind
    if kind == "circle":
        return f"Circle(radius={_num(p['radius'])}{color_arg})"
    if kind == "square":
        return f"Square(side_length={_num(p['side'])}{color_arg})"
    if kind == "rectangle":
        return f"Rectangle(width={_num(p['width'])}, height={_num(p['height'])}{color_arg})"
    if kind == "triangle":
        return f"Triangle(color={color}).scale({_num(p['size'])} / 2)"
    if kind == "polygon":
        points = ", ".join(_vector(point) for point in p["vertices"])
        return f"Polygon({points}{color_arg})"
    if kind == "line":
        return f"Line({_vector(p['start'])}, {_vector(p['end'])}{color_arg})"
    if kind == "arrow":
        return f"Arrow({_vector(p['start'])}, {_vector(p['end'])}, buff=0{color_arg})"
    if kind == "vector":
        return f"Vector(np.array([{_num(p['x'])}, {_num(p['y'])}, 0.0]){color_arg})"
    if kind == "dot":
        return f"Dot(point=np.array([{_num(p['x'])}, {_num(p['y'])}, 0.0]), radius={_num(p['radius'])}{color_arg})"
    if kind in {"axes", "number_plane"}:
        x_range = f"[{_num(p['x_min'])}, {_num(p['x_max'])}, 1]"
        y_range = f"[{_num(p['y_min'])}, {_num(p['y_max'])}, 1]"
        if kind == "axes":
            return f"Axes(x_range={x_range}, y_range={y_range}, x_length={_num(p['x_length'])}, y_length={_num(p['y_length'])}, axis_config={{'color': {color}}})"
        return f"NumberPlane(x_range={x_range}, y_range={y_range}, x_length={_num(p['x_length'])}, y_length={_num(p['y_length'])}, background_line_style={{'stroke_color': {color}, 'stroke_opacity': 0.45}})"
    if kind == "function_graph":
        axes_name = _var(_input_id(inputs, "axes")) if "axes" in inputs else "None"
        expression = _expr_to_numpy(p["expression"])
        start, end = p["x_min"], p["x_max"]
        if axes_name == "None":
            axes_name = f"Axes(x_range=[{_num(start)}, {_num(end)}, 1], y_range=[-4, 8, 1])"
        gaps = sorted({at for at in p.get("discontinuities", []) if start <= at <= end})
        options = ""
        if gaps:
            bounds = sorted({start, end, *gaps})
            # Keep the open endpoints far enough apart for Manim to treat them as separate paths.
            dt = min(0.001, min(right - left for left, right in pairwise(bounds)) / 4)
            # Manim's interior split would open a subpath outside the plot at an endpoint.
            start, end = start + dt if start in gaps else start, end - dt if end in gaps else end
            interior = [float(at) for at in gaps if start < at < end]
            if interior:
                options = f", discontinuities={interior!r}, dt={_num(dt)}"
        return f"{axes_name}.plot(lambda x: {expression}, x_range=[{_num(start)}, {_num(end)}], color={color}{options})"
    if kind == "text":
        return f"Text({p['text']!r}, font_size={int(p['font_size'])}{color_arg}).move_to(np.array([{_num(p['x'])}, {_num(p['y'])}, 0.0]))"
    if kind == "formula":
        return f"MathTex({p['tex']!r}, font_size={int(p['font_size'])}{color_arg}).move_to(np.array([{_num(p['x'])}, {_num(p['y'])}, 0.0]))"
    if kind == "math_terms":
        return f"MathTex(*{p['terms']!r}, font_size={int(p['font_size'])}{color_arg}).move_to(np.array([{_num(p['x'])}, {_num(p['y'])}, 0.0]))"
    if kind == "matrix":
        entries = repr(p["entries"])
        return f"Matrix({entries}, element_to_mobject=lambda entry: MathTex(str(entry), color={color}))"
    if kind == "basis_scene":
        return "VGroup(NumberPlane(x_range=[-4, 4, 1], y_range=[-3, 3, 1]), Vector(RIGHT, color=BLUE), Vector(UP, color=YELLOW))"
    if kind == "scalar_tracker":
        return f"ValueTracker({_num(p['value'])})"
    if kind == "point_on_graph":
        axes_name = _var(_input_id(inputs, "axes"))
        tracker_name = _var(_input_id(inputs, "tracker"))
        x_value = f"{tracker_name}.get_value()"
        y_value = _expr_to_tracker(p["expression"], x_value)
        return ("always_redraw(lambda: Dot(point="
                f"{axes_name}.c2p({x_value}, {y_value}), radius={_num(p['radius'])}, color={color}))")
    if kind == "reactive_secant":
        axes_name = _var(_input_id(inputs, "axes"))
        tracker_name = _var(_input_id(inputs, "tracker"))
        x_start = f"{tracker_name}.get_value()"
        x_end = f"({x_start} + {_num(p['delta'])})"
        y_start = _expr_to_tracker(p["expression"], x_start)
        y_end = _expr_to_tracker(p["expression"], x_end)
        return ("always_redraw(lambda: Line("
                f"{axes_name}.c2p({x_start}, {y_start}), "
                f"{axes_name}.c2p({x_end}, {y_end}), color={color}))")
    if kind == "ellipse":
        return f"Ellipse(width={_num(p['width'])}, height={_num(p['height'])}{color_arg})"
    if kind == "arc":
        return f"Arc(radius={_num(p['radius'])}, start_angle={_num(p['start_angle'])}, angle={_num(p['angle'])}{color_arg})"
    if kind == "regular_polygon":
        return f"RegularPolygon(n={int(p['sides'])}, color={color}).scale({_num(p['radius'])})"
    if kind == "star":
        return f"Star(n={int(p['points'])}, outer_radius={_num(p['outer_radius'])}, inner_radius={_num(p['inner_radius'])}, color={color})"
    if kind == "brace":
        direction = {"up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT"}[p["direction"]]
        return f"Brace({_var(_input_id(inputs, 'object'))}, direction={direction})"
    if kind == "surrounding_rectangle":
        return f"SurroundingRectangle({_var(_input_id(inputs, 'object'))}, buff={_num(p['buff'])}, color={color})"
    if kind == "group":
        sources = [source for _, value in sorted(inputs.items())
                   for source in (value if isinstance(value, list) else [value])]
        return f"VGroup({', '.join(_var(source) for source in sources)})"
    if kind in {"position_value", "velocity_value", "acceleration_value", "force_vector"}:
        return f"np.array([{_num(p['x'])}, {_num(p['y'])}, 0.0])"
    if kind == "gravity_vector":
        return f"np.array([0.0, -{_num(p['g'])}, 0.0])"
    if kind == "mass_value":
        return _num(p["mass"])
    if kind == "force_to_acceleration":
        return f"{_var(_input_id(inputs, 'force'))} / {_var(_input_id(inputs, 'mass'))}"
    if kind == "projectile_path":
        angle = f"{_num(p['angle_degrees'])} * DEGREES"
        speed = _num(p["speed"])
        gravity = _num(p["gravity"])
        height = _num(p["initial_height"])
        flight = _projectile_flight_time(p)
        return ("ParametricFunction(lambda t: np.array(["
                f"{speed} * np.cos({angle}) * t, {height} + {speed} * np.sin({angle}) * t - 0.5 * {gravity} * t**2, 0.0"
                f"]), t_range=(0, {flight}), color={color})")
    if kind in {"kinematic_path", "oscillation_path", "spring_path"}:
        x, y = _analytic_path_position(kind, p, "t", inputs)
        return ("ParametricFunction(lambda t: np.array(["
                f"{x}, {y}, 0.0"
                f"]), t_range=(0, {_num(p['duration'])}), color={color})")
    raise ValueError(f"No object generator for registered kind '{kind}'.")


def _animation_tree(animations: tuple[AnimationIR, ...]):
    stack = list(reversed(animations))
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _sequence_step(child: AnimationIR, expression: str) -> str:
    source_ids = dict.fromkeys(
        source for animation in _animation_tree((child,)) if not animation.children
        for key, value in animation.inputs.items() if key != "path"
        for source in (value if isinstance(value, list) else [value])
    )
    references = [_var(source) for source in source_ids]
    reference = references[0] if len(references) == 1 else f"Group({', '.join(references)})"
    return f"_SequenceStep({reference}, lambda: {expression}, run_time={_num(child.duration)})"


def _animation_expression(animation: AnimationIR, by_id: dict[str, Any]) -> str | None:
    if animation.repeat_count > 1:
        iteration = replace(animation, duration=round(animation.duration / animation.repeat_count, 12), repeat_count=1)
        expression = _animation_expression(iteration, by_id)
        if expression is None:
            return None
        return f"Succession({', '.join(expression for _ in range(animation.repeat_count))})"
    kind = animation.kind
    p = animation.parameters
    inputs = animation.inputs
    run_time = f"run_time={_num(animation.duration)}"
    rate_func = f"rate_func={EASING_RATE_FUNCTIONS[animation.easing]}"
    if animation.property_disjoint:
        obj = _var(_input_id(inputs, "object"))
        if kind in {"shift", "move_to"}:
            position = f"np.array([{_num(p['x'])}, {_num(p['y'])}, 0.0])"
            return f"_PropertyMove({obj}, {position}, relative={kind == 'shift'}, {run_time}, {rate_func})"
        if kind == "motion_animate_style":
            return f"_PropertyStyle({obj}, {_color(p['color'])}, {_num(p['fill_opacity'])}, {run_time}, {rate_func})"
    if kind in ANIMATION_GROUP_KINDS:
        children = []
        for child in animation.children:
            if child.kind == "wait":
                children.append(f"Wait(run_time={_num(child.duration)})")
            elif expression := _animation_expression(child, by_id):
                children.append(_sequence_step(child, expression) if kind == "animation_succession" else expression)
        name = {"animation_group": "AnimationGroup", "animation_succession": "Succession", "animation_lagged_start": "LaggedStart"}[kind]
        lag = f", lag_ratio={_num(p['lag_ratio'])}" if kind == "animation_lagged_start" else ""
        return f"{name}({', '.join(children)}, {run_time}, {rate_func}{lag})"
    if kind.startswith("motion_"):
        return motion_expression(kind, p, inputs, f"{run_time}, {rate_func}")
    raw_obj_id = inputs.get("object")
    obj_id = raw_obj_id[0] if isinstance(raw_obj_id, list) else raw_obj_id
    obj = _var(obj_id) if obj_id else None
    source = by_id.get(obj_id)
    if source and source.kind == "binding_trace_path" and kind in {"create", "write", "fade_in", "fade_out", "uncreate"}:
        # TracedPath changes its point count while an action runs. Morphing to a
        # copied path can produce different point arrays inside Manim's FadeIn.
        reveal = kind in {"create", "write", "fade_in"}
        opacity = "alpha" if reveal else "1 - alpha"
        stroke = f"[{opacity}, 0.0]" if source.parameters["trail_seconds"] else opacity
        return (f"UpdateFromAlphaFunc({obj}, lambda m, alpha: m.set_stroke(opacity={stroke}), "
                f"introducer={reveal}, remover={not reveal}, suspend_mobject_updating=False, {run_time}, {rate_func})")
    if kind == "wait":
        return None
    if kind == "create":
        source = by_id.get(obj_id)
        return f"FadeIn({obj}, {run_time}, {rate_func})" if source and source.kind in {"group", "matrix"} else f"Create({obj}, {run_time}, {rate_func})"
    if kind == "write":
        source = by_id.get(obj_id)
        return f"Write({obj}, {run_time}, {rate_func})" if source and source.kind in {"text", "formula"} else f"FadeIn({obj}, {run_time}, {rate_func})"
    if kind == "fade_in":
        return f"FadeIn({obj}, {run_time}, {rate_func})"
    if kind == "fade_out":
        return f"FadeOut({obj}, {run_time}, {rate_func})"
    if kind == "grow":
        return f"GrowFromCenter({obj}, {run_time}, {rate_func})"
    if kind == "rotate":
        return f"Rotate({obj}, angle={_num(p['angle'])}, {run_time}, {rate_func})"
    if kind == "scale":
        return f"{obj}.animate.scale({_num(p['factor'])}).build().set_run_time({_num(animation.duration)}).set_rate_func({EASING_RATE_FUNCTIONS[animation.easing]})"
    if kind == "shift":
        return f"{obj}.animate.shift(RIGHT * {_num(p['x'])} + UP * {_num(p['y'])}).build().set_run_time({_num(animation.duration)}).set_rate_func({EASING_RATE_FUNCTIONS[animation.easing]})"
    if kind == "move_to":
        return f"{obj}.animate.move_to(np.array([{_num(p['x'])}, {_num(p['y'])}, 0.0])).build().set_run_time({_num(animation.duration)}).set_rate_func({EASING_RATE_FUNCTIONS[animation.easing]})"
    if kind == "indicate":
        return f"Indicate({obj}, {run_time}, {rate_func})"
    if kind == "wiggle":
        return f"Wiggle({obj}, {run_time}, {rate_func})"
    if kind == "flash":
        return f"Flash({obj}, {run_time}, {rate_func})"
    if kind == "circumscribe":
        return f"Circumscribe({obj}, {run_time}, {rate_func})"
    if kind == "uncreate":
        source = by_id.get(obj_id)
        return f"FadeOut({obj}, {run_time}, {rate_func})" if source and source.kind in {"group", "matrix"} else f"Uncreate({obj}, {run_time}, {rate_func})"
    if kind == "transform":
        return f"Transform({obj}, {_var(inputs['target'])}, {run_time}, {rate_func})"
    if kind == "replacement_transform":
        return f"ReplacementTransform({obj}, {_var(inputs['target'])}, {run_time}, {rate_func})"
    if kind == "transform_matching_tex":
        return f"TransformMatchingTex({obj}, {_var(inputs['target'])}, {run_time}, {rate_func})"
    if kind == "apply_matrix":
        matrix = "[" + ", ".join("[" + ", ".join(_num(value) for value in row) + "]"
                                  for row in p["matrix"]) + "]"
        return f"ApplyMatrix({matrix}, {obj}, {run_time}, {rate_func})"
    if kind == "animate_tracker":
        tracker = _var(_input_id(inputs, "tracker"))
        return (f"{tracker}.animate.set_value({_num(p['target_value'])}).build()"
                f".set_run_time({_num(animation.duration)}).set_rate_func({EASING_RATE_FUNCTIONS[animation.easing]})")
    if kind == "move_along_path":
        path = by_id.get(inputs["path"])
        if path and path.kind in {"projectile_path", "kinematic_path", "oscillation_path", "spring_path"}:
            parameters = path.parameters
            path_duration = (_projectile_flight_time(parameters) if path.kind == "projectile_path"
                             else _num(parameters["duration"]))
            physical_time = f"(alpha * {path_duration})"
            x, y = _analytic_path_position(path.kind, parameters, physical_time,
                                           path.inputs)
            return (f"UpdateFromAlphaFunc({obj}, lambda m, alpha: m.move_to(np.array([{x}, {y}, 0.0])), "
                    f"{run_time}, rate_func={EASING_RATE_FUNCTIONS[animation.easing]})")
        return f"MoveAlongPath({obj}, {_var(inputs['path'])}, {run_time}, {rate_func})"
    raise ValueError(f"No animation generator for registered kind '{kind}'.")


def _needs_timed_group(group: list[AnimationIR]) -> bool:
    return group[0].start != group[-1].start or any(item.property_disjoint for item in group)


def _timed_branch(animation: AnimationIR, start: Decimal, end: Decimal, objects: dict[str, ObjectIR]) -> str:
    delay = Decimal(str(animation.start)) - start
    remaining = end - event_end(animation)
    action = _animation_expression(animation, objects)
    steps = []
    if delay:
        steps.append(f"Wait(run_time={_num(float(delay))})")
    steps.append(_sequence_step(animation, action) if action else f"Wait(run_time={_num(animation.duration)})")
    if remaining:
        steps.append(f"Wait(run_time={_num(float(remaining))})")
    return f"Succession({', '.join(steps)})" if len(steps) > 1 else steps[0]


def _generate_code(ir: SceneIR) -> tuple[str, list[SourceMapEntry]]:
    three_d_view = any(obj.kind.startswith("three_d_") for obj in ir.objects) or any(
        animation.kind.startswith("camera_") for animation in ir.animations
    )
    scene_base = ir.scene_class
    lines = [
        "from manim import *",
        "import numpy as np",
        "",
        f"config.frame_rate = {ir.config.frame_rate}",
        f"config.frame_width = {_num(ir.config.frame_width)}",
        f"config.frame_height = {_num(ir.config.frame_height)}",
        "",
        f"class GeneratedScene({scene_base}):",
        "    def construct(self):",
        f"        self.camera.background_color = {_color(ir.config.background)}",
    ]
    if ir.config.pixel_width is not None and ir.config.pixel_height is not None:
        lines.insert(6, f"config.pixel_width = {ir.config.pixel_width}")
        lines.insert(7, f"config.pixel_height = {ir.config.pixel_height}")
    kinds = {obj.kind for obj in ir.objects}
    followers = follow_anchors(ir)
    for needed, preamble in ((any(kind.startswith("binding_") for kind in kinds), REACTIVE_PREAMBLE),
                             (any(kind.startswith("mechanics_") for kind in kinds), PHYSICS_PREAMBLE),
                             ("plot_tangent_at_x" in kinds, TANGENT_PREAMBLE),
                             (bool(kinds & FOLLOWING_KINDS) or bool(followers), FOLLOW_PREAMBLE)):
        if needed:
            before_class = next(index for index, line in enumerate(lines) if line.startswith("class GeneratedScene"))
            lines[before_class:before_class] = [*preamble.splitlines(), "", ""]
    all_animations = tuple(_animation_tree(ir.animations))
    event_groups = timeline_windows(ir.animations)
    if any(_needs_timed_group(group) for group in event_groups) or any(
            animation.kind == "animation_succession" for animation in all_animations):
        before_class = next(index for index, line in enumerate(lines) if line.startswith("class GeneratedScene"))
        lines[before_class:before_class] = [*SEQUENCE_PREAMBLE.splitlines(), "", ""]
    if any(animation.property_disjoint for animation in ir.animations):
        before_class = next(index for index, line in enumerate(lines) if line.startswith("class GeneratedScene"))
        lines[before_class:before_class] = [*PROPERTY_ANIMATIONS.splitlines(), "", ""]
    if three_d_view:
        lines.append("        self.set_camera_orientation(phi=65 * DEGREES, theta=-45 * DEGREES)")
    source_map: list[SourceMapEntry] = []

    def mark(item: AnimationIR | ObjectIR, line: int, event_id: str | None = None) -> None:
        source_map.append(SourceMapEntry(startLine=line, endLine=line, nodeId=item.node_id, eventId=event_id,
            projectId=ir.project_id, sceneId=ir.scene_id, operation=item.kind,
            parameters=tuple(sorted(key for key in item.parameters if not key.startswith("__")))))

    def mark_animation(item: AnimationIR) -> None:
        for child in _animation_tree((item,)):
            mark(child, len(lines), child.event_id or item.event_id)

    object_map = {obj.node_id: obj for obj in ir.objects}
    for obj in ir.objects:
        expression = _object_expression(obj, obj.inputs)
        if obj.node_id in followers:
            expression = f"_follow_until_shown({expression}, {_var(followers[obj.node_id][0])})"
        lines.append(f"        {_var(obj.node_id)} = {expression}")
        mark(obj, len(lines))

    initially_visible = _initially_visible([animation for animation in all_animations if not animation.children])
    if initially_visible:
        lines.append(f"        self.add({', '.join(_var(node_id) for node_id in initially_visible)})")

    current_time = 0.0
    for group in event_groups:
        start = group[0].start
        if start > current_time:
            lines.append(f"        self.wait({_num(start - current_time)})")
        if _needs_timed_group(group):
            end = max(event_end(event) for event in group)
            lines.append("        self.play(AnimationGroup(")
            for event in group:
                lines.append(f"            {_timed_branch(event, Decimal(str(start)), end, object_map)},")
                mark_animation(event)
            lines.append("            lag_ratio=0,")
            lines.append("        ))")
            current_time = float(end)
            continue
        play_items: list[tuple[AnimationIR, str]] = []
        play_durations: list[float] = []
        camera_move: AnimationIR | None = None
        ambient_rotation: AnimationIR | None = None
        for animation in group:
            if animation.kind == "camera_set_orientation":
                lines.append(f"        self.set_camera_orientation({_camera_parameters(animation.parameters)})")
                mark_animation(animation)
                continue
            if animation.kind == "camera_move":
                camera_move = animation
                continue
            if animation.kind == "camera_ambient_rotation":
                ambient_rotation = animation
                continue
            if animation.kind in {"camera_fixed_in_frame", "camera_fixed_orientation"}:
                method = "add_fixed_in_frame_mobjects" if animation.kind == "camera_fixed_in_frame" else "add_fixed_orientation_mobjects"
                lines.append(f"        self.{method}({_var(_input_id(animation.inputs, 'object'))})")
                mark_animation(animation)
                continue
            expression = _animation_expression(animation, object_map)
            if expression is not None:
                play_items.append((animation, expression))
                play_durations.append(animation.duration)
        if ambient_rotation:
            p = ambient_rotation.parameters
            lines.append(f"        self.begin_ambient_camera_rotation(rate={_num(p['degrees_per_second'])} * DEGREES, about={p['axis']!r})")
            mark_animation(ambient_rotation)
        if camera_move:
            added = f", added_anims=[{', '.join(expression for _, expression in play_items)}]" if play_items else ""
            rate = EASING_RATE_FUNCTIONS[camera_move.easing]
            lines.append(f"        self.move_camera({_camera_parameters(camera_move.parameters)}{added}, "
                         f"run_time={_num(camera_move.duration)}, rate_func={rate})")
            mark_animation(camera_move)
            for item, _ in play_items:
                mark_animation(item)
            play_durations.append(camera_move.duration)
        elif play_items:
            if len(play_items) == 1:
                item, expression = play_items[0]
                lines.append(f"        self.play({expression})")
                mark_animation(item)
            else:
                lines.append("        self.play(AnimationGroup(")
                for item, expression in play_items:
                    lines.append(f"            {expression},")
                    mark_animation(item)
                lines.append("            lag_ratio=0," )
                lines.append("        ))")
        remaining = max(event.duration for event in group) - max(play_durations, default=0)
        if remaining > 0:
            lines.append(f"        self.wait({_num(remaining)})")
            for item in group:
                if item.kind == "wait":
                    mark_animation(item)
        if ambient_rotation:
            lines.append(f"        self.stop_ambient_camera_rotation(about={ambient_rotation.parameters['axis']!r})")
        current_time = max(current_time, max(event.start + event.duration for event in group))
    if not ir.animations:
        lines.append("        self.wait(0.2)")
    return "\n".join(lines) + "\n", source_map


def _camera_parameters(parameters: dict[str, Any]) -> str:
    angles = ", ".join(f"{arg}={_num(parameters[field])} * DEGREES" for arg, field in (
        ("phi", "phi_degrees"), ("theta", "theta_degrees"), ("gamma", "roll_degrees"),
    ))
    return f"{angles}, zoom={_num(parameters['zoom'])}"


def compile_analysis(analysis: IRAnalysis, *, production_export: bool = False) -> CompileResult:
    findings = analysis.validation.math_findings
    if analysis.ir is None:
        return CompileResult(valid=False, issues=analysis.validation.issues, mathFindings=findings)
    with stage("compilation") as observation:
        try:
            lowered = _lower_scene(analysis.ir, analysis.validation.parameters)
            if production_export:
                width, height = preset_pixel_dimensions("production")
                lowered = replace(lowered, config=lowered.config.model_copy(update={
                    "quality": "production", "pixel_width": width, "pixel_height": height,
                }))
            code, source_map = _generate_code(lowered)
        except (KeyError, ValueError, SyntaxError) as error:
            observation.update(outcome="invalid", error_type=type(error).__name__)
            return CompileResult(valid=False, issues=[ValidationIssue(code="compiler.unsupported", message=str(error))],
                                 mathFindings=findings)
        return CompileResult(valid=True, code=code, issues=[], sourceMap=source_map, mathFindings=findings,
                             irDigest=analysis.ir.digest(), compilerVersion=compiler_version(), renderProfile=lowered.config)


def compile_ir(ir: AnimationSceneIR) -> CompileResult:
    return compile_analysis(validate_imported_ir(ir))


def compile_graph(graph: NodeGraph, timeline: list[TimelineEvent], config: SceneConfig, *,
                  project_id: str | None = None, scene_id: str | None = None) -> CompileResult:
    return compile_analysis(migrate_editor_scene(graph, timeline, config, project_id=project_id, scene_id=scene_id))
