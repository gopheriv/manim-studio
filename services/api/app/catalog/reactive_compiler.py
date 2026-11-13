from __future__ import annotations

from typing import Any

from .compiler import ObjectEmitter, _color, _input_id, _num, _var, _vector
from .plotting_compiler import _expression


REACTIVE_PREAMBLE = '''
def _bounded_number(function, *values):
    try:
        with np.errstate(all="ignore"):
            result = float(function(*(np.float64(value) for value in values)))
        return max(-100.0, min(100.0, result)) if np.isfinite(result) else 0.0
    except (ArithmeticError, ValueError, TypeError):
        return 0.0

class _CalculatedTracker:
    def __init__(self, evaluate):
        self.evaluate = evaluate

    def get_value(self):
        return self.evaluate()

def _live_angle(vertex, first, second, radius, color):
    u, v = first - vertex, second - vertex
    a = np.arctan2(u[1], u[0])
    b = np.arctan2(v[1], v[0])
    angle = (b - a + PI) % TAU - PI
    return Arc(radius=radius, start_angle=a, angle=angle or 0.001, arc_center=vertex, color=color)

def _live_arrow(start, end, color):
    if np.linalg.norm(end - start) < 0.0001:
        end = start + 0.0001 * RIGHT
    return Arrow(start, end, buff=0, color=color)
'''.strip()


def _object(inputs: dict[str, Any], handle: str) -> str:
    return _var(_input_id(inputs, handle))


def _scalar(inputs: dict[str, Any], handle: str = "tracker") -> str:
    return f"{_object(inputs, handle)}.get_value()" if handle in inputs else "0.0"


def _center(inputs: dict[str, Any], handle: str) -> str:
    return f"{_object(inputs, handle)}.get_center()"


def _evaluate(expr: str, variables: str, *values: str) -> str:
    return f"_bounded_number(lambda {variables}: {_expression(expr)}, {', '.join(values)})"


def _xy(x: str, y: str, inputs: dict[str, Any]) -> str:
    if "axes" in inputs:
        return f"{_object(inputs, 'axes')}.c2p({x}, {y})"
    return f"np.array([{x}, {y}, 0.0])"


def _dot(point: str, p: dict[str, Any]) -> str:
    return f"Dot({point}, radius={_num(p['radius'])}, color={_color(p['color'])})"


def _decimal(value: str, p: dict[str, Any]) -> str:
    return f"DecimalNumber({value}, num_decimal_places={int(p['precision'])}, font_size={int(p['font_size'])}, color={_color(p['color'])})"


def _redraw(expression: str) -> str:
    return f"always_redraw(lambda: {expression})"


def _area(p: dict[str, Any], inputs: dict[str, Any], *, rectangles: bool) -> str:
    axes, value = _object(inputs, "axes"), _scalar(inputs)
    low, high = _num(p["x_min"]), _num(p["x_max"])
    color, opacity = _color(p["color"]), _num(p["opacity"])
    y = _evaluate(p["expression"], "x", "x")
    curve = f"{axes}.plot(lambda x: {y}, x_range=[{low}, {high}])"
    if rectangles:
        count = f"max(1, min(40, int(round({value}))))"
        redraw = _redraw(f"{axes}.get_riemann_rectangles(_curve, x_range=[{low}, {high}], dx=({high} - {low}) / {count}, color={color}, fill_opacity={opacity})")
    else:
        bound = f"np.clip({value}, {low} + min(0.001, ({high} - {low}) / 2), {high})"
        redraw = _redraw(f"{axes}.get_area(_curve, x_range=({low}, {bound}), color={color}, opacity={opacity})")
    return f"(lambda _curve: {redraw})({curve})"


def _coordinate_label(p: dict[str, Any], inputs: dict[str, Any]) -> str:
    axes, point = _object(inputs, "axes"), _object(inputs, "point")
    punctuation = lambda s: f"Text({s!r}, font_size={p['font_size']}, color={_color(p['color'])})"
    items = [punctuation("("), _decimal("_xy[0]", p), punctuation(","), _decimal("_xy[1]", p), punctuation(")")]
    return _redraw(f"(lambda _xy: VGroup({', '.join(items)}).arrange(RIGHT, buff=0.03).next_to({point}, UP, buff=0.15))({axes}.point_to_coords({point}.get_center()))")


def _distance(p: dict[str, Any], inputs: dict[str, Any]) -> str:
    first, second = _center(inputs, "first"), _center(inputs, "second")
    decimal = _decimal("np.linalg.norm(_second - _first)", p)
    return _redraw(f"(lambda _first, _second: VGroup(Line(_first, _second, color={_color(p['color'])}), {decimal}.move_to((_first + _second) / 2 + 0.22 * UP)))({first}, {second})")


def _tangent(p: dict[str, Any], inputs: dict[str, Any]) -> str:
    axes, value = _object(inputs, "axes"), _scalar(inputs)
    span = _num(p["half_span"])
    derivative = "(_f(_x + 0.001) - _f(_x - 0.001)) / 0.002"
    line = f"Line({axes}.c2p(_x - {span}, _y - _slope * {span}), {axes}.c2p(_x + {span}, _y + _slope * {span}), color={_color(p['color'])})"
    fn = _evaluate(p["expression"], "x", "x")
    return _redraw(f"(lambda _x, _f: (lambda _y, _slope: {line})(_f(_x), {derivative}))({value}, lambda x: {fn})")


def _function_curve(p: dict[str, Any], i: dict[str, Any]) -> str:
    axes, value = _object(i, "axes"), _scalar(i)
    y = _evaluate(p["expression"], "x, t", "x", "_t")
    return _redraw(f"(lambda _t: {axes}.plot(lambda x: {y}, x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}, 0.08], color={_color(p['color'])}))({value})")


def _parametric_point(p: dict[str, Any], i: dict[str, Any]) -> str:
    value = _scalar(i)
    x, y = (_evaluate(p[f"{axis}_expression"], "t", value) for axis in ("x", "y"))
    return _redraw(_dot(_xy(x, y, i), p))


def _trace(p: dict[str, Any], i: dict[str, Any]) -> str:
    duration = _num(p["trail_seconds"]) if p["trail_seconds"] else "None"
    return f"TracedPath({_object(i, 'object')}.get_center, stroke_width={_num(p['width'])}, stroke_color={_color(p['color'])}, dissipating_time={duration})"


def _follow(p: dict[str, Any], i: dict[str, Any]) -> str:
    reference = _object(i, "reference")
    direction = {"up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT"}[p["direction"]]
    args = f"{reference}, {direction}, buff={_num(p['gap'])}"
    return f"{_object(i, 'object')}.copy().next_to({args}).add_updater(lambda _label: _label.next_to({args}))"


REACTIVE_OBJECT_EMITTERS: dict[str, ObjectEmitter] = {
    "binding_angle_marker": lambda p, i: _redraw(f"_live_angle({_center(i, 'vertex')}, {_center(i, 'first')}, {_center(i, 'second')}, {_num(p['radius'])}, {_color(p['color'])})"),
    "binding_area_under_curve": lambda p, i: _area(p, i, rectangles=False),
    "binding_coordinate_label": _coordinate_label,
    "binding_decimal_readout": lambda p, i: _redraw(f"{_decimal(_scalar(i), p)}.move_to({_vector(p['position'])})"),
    "binding_distance_segment": _distance,
    "binding_function_curve": _function_curve,
    "binding_orbit_path": lambda p, i: _redraw(f"Arc(radius={_num(p['radius'])}, start_angle={_num(p['start_angle'])}, angle=float(np.clip({_scalar(i)}, -TAU, TAU)) or 0.001, arc_center={_vector(p['center'])}, color={_color(p['color'])})"),
    "binding_parametric_point": _parametric_point,
    "binding_redraw_arrow": lambda p, i: _redraw(f"_live_arrow({_center(i, 'first')}, {_center(i, 'second')}, {_color(p['color'])})"),
    "binding_redraw_circle": lambda p, i: _redraw(f"Circle(radius=float(np.clip(abs({_scalar(i)}), 0.05, 8)), color={_color(p['color'])}).move_to({_vector(p['center'])})"),
    "binding_slider_dot": lambda p, i: _redraw(_dot(f"{_object(i, 'line')}.number_to_point({_scalar(i)})", p)),
    "binding_trace_path": _trace,
    "binding_tracker_expression": lambda p, i: f"_CalculatedTracker(lambda: {_evaluate(p['expression'], 'a, b', _scalar(i, 'left'), _scalar(i, 'right'))})",
    "binding_vector_from_trackers": lambda p, i: _redraw(f"_live_arrow({_xy('0', '0', i)}, {_xy(_scalar(i, 'x'), _scalar(i, 'y'), i)}, {_color(p['color'])})"),
    "binding_tangent_line": _tangent,
    "binding_riemann_rectangles": lambda p, i: _area(p, i, rectangles=True),
    "binding_follow_object": _follow,
    "binding_interpolate_point": lambda p, i: _redraw(_dot(f"interpolate({_center(i, 'first')}, {_center(i, 'second')}, float(np.clip({_scalar(i)}, 0, 1)))", p)),
}
