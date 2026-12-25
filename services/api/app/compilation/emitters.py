"""ManimCE Python expression emitters for core objects, analytic motion paths, and animations."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from itertools import pairwise
from typing import Any

from ..catalog.animation import ANIMATION_GROUP_KINDS
from ..catalog.animation_compiler import motion_expression
from ..catalog.compiler import OBJECT_EMITTERS
from ..temporal import event_end, is_2d_camera_kind
from .analysis import _animation_tree
from .ir_models import (
    EASING_RATE_FUNCTIONS,
    AnimationIR,
    ObjectIR,
    _color,
    _expr_to_numpy,
    _expr_to_tracker,
    _input_id,
    _num,
    _var,
    _vector,
)


def _projectile_flight_time(parameters: dict[str, Any]) -> str:
    speed = _num(parameters["speed"])
    angle = f"{_num(parameters['angle_degrees'])} * DEGREES"
    gravity = _num(parameters["gravity"])
    height = _num(parameters["initial_height"])
    vertical_speed = f"({speed} * np.sin({angle}))"
    return f"(({vertical_speed} + np.sqrt({vertical_speed}**2 + 2 * {gravity} * {height})) / {gravity})"


def _analytic_path_position(
    kind: str,
    parameters: dict[str, Any],
    physical_time: str,
    inputs: dict[str, str | list[str]] | None = None,
) -> tuple[str, str]:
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

        x = (
            f"({axis_value('position', 'x0', 0)} + {axis_value('velocity', 'vx', 0)} * {physical_time} "
            f"+ 0.5 * {axis_value('acceleration', 'ax', 0)} * {physical_time}**2)"
        )
        y = (
            f"({axis_value('position', 'y0', 1)} + {axis_value('velocity', 'vy', 1)} * {physical_time} "
            f"+ 0.5 * {axis_value('acceleration', 'ay', 1)} * {physical_time}**2)"
        )
        return x, y
    if kind == "oscillation_path":
        phase = f"(2 * PI * {_num(parameters['frequency'])} * {physical_time} + {_num(parameters['phase'])})"
        x = f"({_num(parameters['center_x'])} + {_num(parameters['amplitude'])} * np.cos({phase}))"
        return x, _num(parameters["center_y"])
    if kind == "spring_path":
        omega = f"np.sqrt({_num(parameters['spring_constant'])} / {_var(_input_id(inputs, 'mass'))})"
        x = (
            f"({_num(parameters['center_x'])} + {_num(parameters['displacement'])} * np.cos({omega} * {physical_time}) "
            f"+ ({_num(parameters['initial_velocity'])} / {omega}) * np.sin({omega} * {physical_time}))"
        )
        return x, _num(parameters["center_y"])
    raise ValueError(f"No analytic motion equation for path kind '{kind}'.")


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
            dt = min(0.001, min(right - left for left, right in pairwise(bounds)) / 4)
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
        return (
            "always_redraw(lambda: Dot(point="
            f"{axes_name}.c2p({x_value}, {y_value}), radius={_num(p['radius'])}, color={color}))"
        )
    if kind == "reactive_secant":
        axes_name = _var(_input_id(inputs, "axes"))
        tracker_name = _var(_input_id(inputs, "tracker"))
        x_start = f"{tracker_name}.get_value()"
        x_end = f"({x_start} + {_num(p['delta'])})"
        y_start = _expr_to_tracker(p["expression"], x_start)
        y_end = _expr_to_tracker(p["expression"], x_end)
        return (
            "always_redraw(lambda: Line("
            f"{axes_name}.c2p({x_start}, {y_start}), "
            f"{axes_name}.c2p({x_end}, {y_end}), color={color}))"
        )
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
        sources = [source for _, value in sorted(inputs.items()) for source in (value if isinstance(value, list) else [value])]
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
        return (
            "ParametricFunction(lambda t: np.array(["
            f"{speed} * np.cos({angle}) * t, {height} + {speed} * np.sin({angle}) * t - 0.5 * {gravity} * t**2, 0.0"
            f"]), t_range=(0, {flight}), color={color})"
        )
    if kind in {"kinematic_path", "oscillation_path", "spring_path"}:
        x, y = _analytic_path_position(kind, p, "t", inputs)
        return f"ParametricFunction(lambda t: np.array([{x}, {y}, 0.0]), t_range=(0, {_num(p['duration'])}), color={color})"
    raise ValueError(f"No object generator for registered kind '{kind}'.")


def _sequence_step(child: AnimationIR, expression: str) -> str:
    source_ids = dict.fromkeys(
        source
        for animation in _animation_tree((child,))
        if not animation.children
        for key, value in animation.inputs.items()
        if key != "path"
        for source in (value if isinstance(value, list) else [value])
    )
    references = [_var(source) for source in source_ids]
    if not references and any(is_2d_camera_kind(animation.kind) for animation in _animation_tree((child,))):
        reference = "self.camera.frame"
    else:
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
    if is_2d_camera_kind(kind):
        chain = "self.camera.frame.animate"
        if kind == "camera_pan" or p.get("relative"):
            chain += f".shift(RIGHT * {_num(p.get('x', 0.0))} + UP * {_num(p.get('y', 0.0))})"
        elif "x" in p or "y" in p:
            chain += f".move_to(np.array([{_num(p.get('x', 0.0))}, {_num(p.get('y', 0.0))}, 0.0]))"
        if "width" in p:
            chain += f".set(width={_num(p['width'])})"
        elif "scale" in p:
            chain += f".scale({_num(p['scale'])})"
        elif "zoom" in p:
            chain += f".set(width=config.frame_width / {_num(p['zoom'])})"
        return (
            f"{chain}.build().set_run_time({_num(animation.duration)})"
            f".set_rate_func({EASING_RATE_FUNCTIONS[animation.easing]})"
        )
    raw_obj_id = inputs.get("object")
    obj_id = raw_obj_id[0] if isinstance(raw_obj_id, list) else raw_obj_id
    obj = _var(obj_id) if obj_id else None
    source = by_id.get(obj_id)
    if source and source.kind == "binding_trace_path" and kind in {"create", "write", "fade_in", "fade_out", "uncreate"}:
        reveal = kind in {"create", "write", "fade_in"}
        opacity = "alpha" if reveal else "1 - alpha"
        stroke = f"[{opacity}, 0.0]" if source.parameters["trail_seconds"] else opacity
        return (
            f"UpdateFromAlphaFunc({obj}, lambda m, alpha: m.set_stroke(opacity={stroke}), "
            f"introducer={reveal}, remover={not reveal}, suspend_mobject_updating=False, {run_time}, {rate_func})"
        )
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
        # An easing ends at 1, which would leave the object enlarged and yellow: ease there and back instead.
        # The preview (scene_evaluator) uses the same curve.
        return f"Indicate({obj}, {run_time}, rate_func=lambda t: np.sin(PI * {EASING_RATE_FUNCTIONS[animation.easing]}(t)))"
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
        matrix = "[" + ", ".join("[" + ", ".join(_num(value) for value in row) + "]" for row in p["matrix"]) + "]"
        return f"ApplyMatrix({matrix}, {obj}, {run_time}, {rate_func})"
    if kind == "animate_tracker":
        tracker = _var(_input_id(inputs, "tracker"))
        return (
            f"{tracker}.animate.set_value({_num(p['target_value'])}).build()"
            f".set_run_time({_num(animation.duration)}).set_rate_func({EASING_RATE_FUNCTIONS[animation.easing]})"
        )
    if kind == "move_along_path":
        path = by_id.get(inputs["path"])
        if path and path.kind in {"projectile_path", "kinematic_path", "oscillation_path", "spring_path"}:
            parameters = path.parameters
            path_duration = _projectile_flight_time(parameters) if path.kind == "projectile_path" else _num(parameters["duration"])
            physical_time = f"(alpha * {path_duration})"
            x, y = _analytic_path_position(path.kind, parameters, physical_time, path.inputs)
            return (
                f"UpdateFromAlphaFunc({obj}, lambda m, alpha: m.move_to(np.array([{x}, {y}, 0.0])), "
                f"{run_time}, rate_func={EASING_RATE_FUNCTIONS[animation.easing]})"
            )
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


def _camera_parameters(parameters: dict[str, Any]) -> str:
    angles = ", ".join(
        f"{arg}={_num(parameters[field])} * DEGREES"
        for arg, field in (("phi", "phi_degrees"), ("theta", "theta_degrees"), ("gamma", "roll_degrees"))
    )
    return f"{angles}, zoom={_num(parameters['zoom'])}"
