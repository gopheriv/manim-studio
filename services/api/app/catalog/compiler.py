from __future__ import annotations

from typing import Any, Callable


def _num(value: float | int) -> str:
    return repr(float(value))


def _vector(point: list[float] | tuple[float, float]) -> str:
    return f"np.array([{_num(point[0])}, {_num(point[1])}, 0.0])"


def _color(value: str) -> str:
    return f"ManimColor({value!r})"


def _var(node_id: str) -> str:
    if node_id.isascii() and node_id.isalnum():
        return f"obj_{node_id}"
    encoded = "".join(
        char if char.isascii() and char.isalnum()
        else "_u_" if char == "_"
        else f"_x{ord(char):x}_"
        for char in node_id
    )
    return f"obj_{encoded}"


def _input_id(inputs: dict[str, str | list[str]], key: str) -> str:
    value = inputs[key]
    return value[0] if isinstance(value, list) else value


def _direction(name: str) -> str:
    return {
        "right": "RIGHT", "left": "LEFT", "up": "UP", "down": "DOWN",
        "upper_right": "UR", "upper_left": "UL", "lower_right": "DR", "lower_left": "DL",
    }[name]


ObjectEmitter = Callable[[dict[str, Any], dict[str, str | list[str]]], str]


def _geometry_emitters() -> dict[str, ObjectEmitter]:
    def angle(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        return f"Angle({_var(_input_id(i, 'line1'))}, {_var(_input_id(i, 'line2'))}, radius={_num(p['radius'])}, color={_color(p['color'])})"

    def dashed_line(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        return f"DashedLine({_vector(p['start'])}, {_vector(p['end'])}, dash_length={_num(p['dash_length'])}, color={_color(p['color'])})"

    def dashed_arrow(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        arrow = f"Arrow({_vector(p['start'])}, {_vector(p['end'])}, buff=0, color={_color(p['color'])})"
        return f"DashedVMobject({arrow}, num_dashes={int(p['dash_count'])}, dashed_ratio={_num(p['dashed_ratio'])})"

    def curved(p: dict[str, Any], _i: dict[str, str | list[str]], symbol: str) -> str:
        return f"{symbol}({_vector(p['start'])}, {_vector(p['end'])}, angle={_num(p['angle'])}, color={_color(p['color'])})"

    def tangent(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        return f"TangentLine({_var(_input_id(i, 'graph'))}, {_num(p['alpha'])}, length={_num(p['length'])}, color={_color(p['color'])})"

    def secant(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        graph = _var(_input_id(i, "graph"))
        return (f"Line({graph}.point_from_proportion({_num(p['alpha_start'])}), "
                f"{graph}.point_from_proportion({_num(p['alpha_end'])}), color={_color(p['color'])})")

    def bezier(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        return f"CubicBezier({', '.join(_vector(point) for point in p['points'])}, color={_color(p['color'])})"

    def quadratic(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        start, control, end = (_vector(point) for point in p["points"])
        first_handle = f"({start} + (2.0 / 3.0) * ({control} - {start}))"
        second_handle = f"({end} + (2.0 / 3.0) * ({control} - {end}))"
        return f"CubicBezier({start}, {first_handle}, {second_handle}, {end}, color={_color(p['color'])})"

    def arc_between(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        return f"ArcBetweenPoints({_vector(p['start'])}, {_vector(p['end'])}, angle={_num(p['angle'])}, color={_color(p['color'])})"

    def annulus(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        if p["inner_radius"] >= p["outer_radius"]:
            raise ValueError("Annulus inner radius must be smaller than its outer radius.")
        return (f"Annulus(inner_radius={_num(p['inner_radius'])}, outer_radius={_num(p['outer_radius'])}, "
                f"fill_opacity={_num(p['fill_opacity'])}, color={_color(p['color'])})")

    def sector(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        return (f"Sector(radius={_num(p['radius'])}, start_angle={_num(p['start_angle'])}, angle={_num(p['angle'])}, "
                f"fill_opacity={_num(p['fill_opacity'])}, color={_color(p['color'])})")

    def annular_sector(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        if p["inner_radius"] >= p["outer_radius"]:
            raise ValueError("Annular sector inner radius must be smaller than its outer radius.")
        return (f"AnnularSector(inner_radius={_num(p['inner_radius'])}, outer_radius={_num(p['outer_radius'])}, "
                f"start_angle={_num(p['start_angle'])}, angle={_num(p['angle'])}, "
                f"fill_opacity={_num(p['fill_opacity'])}, color={_color(p['color'])})")

    def right_angle(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        return f"RightAngle({_var(_input_id(i, 'line1'))}, {_var(_input_id(i, 'line2'))}, length={_num(p['length'])}, color={_color(p['color'])})"

    def smooth_path(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        points = ", ".join(_vector(point) for point in p["points"])
        return f"VMobject(color={_color(p['color'])}).set_points_smoothly([{points}])"

    def boolean(p: dict[str, Any], i: dict[str, str | list[str]], symbol: str) -> str:
        first, second = _var(_input_id(i, "subject")), _var(_input_id(i, "clip"))
        return f"{symbol}({first}.copy(), {second}.copy(), color={_color(p['color'])})"

    def double_arrow(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        return f"DoubleArrow({_vector(p['start'])}, {_vector(p['end'])}, buff=0, color={_color(p['color'])})"

    def tangent_marker(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        graph = _var(_input_id(i, "graph"))
        start = f"{graph}.point_from_proportion({_num(p['alpha'])})"
        direction = f"TangentLine({graph}, {_num(p['alpha'])}).get_unit_vector()"
        end = f"({start} + {_num(p['length'])} * {direction})"
        return f"Arrow({start}, {end}, buff=0, color={_color(p['color'])})"

    def endpoint_brace(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        direction = {"up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT"}[p["direction"]]
        return f"BraceBetweenPoints({_vector(p['start'])}, {_vector(p['end'])}, direction={direction}, color={_color(p['color'])})"

    return {
        "angle_marker": angle,
        "dashed_line": dashed_line,
        "dashed_arrow": dashed_arrow,
        "curved_arrow": lambda p, i: curved(p, i, "CurvedArrow"),
        "curved_double_arrow": lambda p, i: curved(p, i, "CurvedDoubleArrow"),
        "tangent_line": tangent,
        "secant_line": secant,
        "cubic_bezier": bezier,
        "quadratic_bezier": quadratic,
        "arc_between_points": arc_between,
        "annulus": annulus,
        "sector": sector,
        "annular_sector": annular_sector,
        "right_angle_marker": right_angle,
        "smooth_path": smooth_path,
        "boolean_union": lambda p, i: boolean(p, i, "Union"),
        "boolean_intersection": lambda p, i: boolean(p, i, "Intersection"),
        "boolean_difference": lambda p, i: boolean(p, i, "Difference"),
        "boolean_exclusion": lambda p, i: boolean(p, i, "Exclusion"),
        "double_arrow": double_arrow,
        "tangent_marker": tangent_marker,
        "endpoint_brace": endpoint_brace,
    }


def _layout_emitters() -> dict[str, ObjectEmitter]:
    def obj(i: dict[str, str | list[str]]) -> str:
        return _var(_input_id(i, "object"))

    def ref(i: dict[str, str | list[str]]) -> str:
        return _var(_input_id(i, "target"))

    def single(method: str, args: Callable[[dict[str, Any]], str] | None = None) -> ObjectEmitter:
        def emit(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
            suffix = f"({args(p)})" if args else "()"
            return f"{obj(i)}.copy().{method}{suffix}"
        return emit

    def arrange(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        values = i.get("objects", [])
        members = values if isinstance(values, list) else [values]
        group = f"VGroup({', '.join(f'{_var(item)}.copy()' for item in members)})"
        return f"{group}.arrange(direction={_direction(p['direction'])}, buff={_num(p['buff'])})"

    def arrange_grid(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        values = i.get("objects", [])
        members = values if isinstance(values, list) else [values]
        group = f"VGroup({', '.join(f'{_var(item)}.copy()' for item in members)})"
        return (f"{group}.arrange_in_grid(rows={int(p['rows'])}, cols={int(p['cols'])}, "
                f"buff=({_num(p['buff_x'])}, {_num(p['buff_y'])}))")

    def two(method: str, args: Callable[[dict[str, Any]], str] | None = None) -> ObjectEmitter:
        def emit(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
            suffix = f", {args(p)}" if args else ""
            return f"{obj(i)}.copy().{method}({ref(i)}{suffix})"
        return emit

    def fit_frame(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        value = obj(i)
        scale = f"min(1.0, {_num(p['max_width'])} / {value}.width, {_num(p['max_height'])} / {value}.height)"
        return f"{value}.copy().scale({scale})"

    return {
        "layout_arrange": arrange,
        "layout_arrange_grid": arrange_grid,
        "layout_next_to": two("next_to", lambda p: f"direction={_direction(p['direction'])}, buff={_num(p['buff'])}"),
        "layout_align_to": two("align_to", lambda p: f"direction={_direction(p['direction'])}"),
        "layout_to_edge": single("to_edge", lambda p: f"{_direction(p['direction'])}, buff={_num(p['buff'])}"),
        "layout_to_corner": single("to_corner", lambda p: f"{_direction(p['direction'])}, buff={_num(p['buff'])}"),
        "layout_center": single("move_to", lambda _p: "ORIGIN"),
        "layout_match_width": two("match_width"),
        "layout_match_height": two("match_height"),
        "layout_match_x": two("match_x"),
        "layout_match_y": two("match_y"),
        "layout_fit_frame": fit_frame,
        "layout_set_fill": single("set_fill", lambda p: f"color={_color(p['color'])}, opacity={_num(p['opacity'])}"),
        "layout_set_stroke": single("set_stroke", lambda p: f"color={_color(p['color'])}, width={_num(p['width'])}, opacity={_num(p['opacity'])}"),
        "layout_set_color": single("set_color", lambda p: _color(p["color"])),
        "layout_set_opacity": single("set_opacity", lambda p: _num(p["opacity"])),
        "layout_set_z_index": single("set_z_index", lambda p: str(int(p["z_index"]))),
        "layout_set_depth": single("set_z", lambda p: _num(p["z"])),
        "layout_set_shade_in_3d": single("set_shade_in_3d", lambda p: repr(p["enabled"])),
        "layout_set_sheen": single("set_sheen", lambda p: f"{_num(p['factor'])}, direction={_vector(p['direction'])}"),
        "layout_copy": lambda _p, i: f"{obj(i)}.copy()",
        "layout_reverse_points": single("reverse_points"),
        "layout_flip": single("flip", lambda p: "UP" if p["axis"] == "horizontal" else "RIGHT"),
        "layout_stretch": single("stretch", lambda p: f"{_num(p['factor'])}, dim={{'vertical': 0, 'horizontal': 1, 'depth': 2}}[{p['axis']!r}]"),
        "layout_stretch_width": single("stretch_to_fit_width", lambda p: _num(p["width"])),
        "layout_stretch_height": single("stretch_to_fit_height", lambda p: _num(p["height"])),
        "layout_rotate_about_point": single("rotate", lambda p: f"{_num(p['angle'])}, about_point={_vector(p['point'])}"),
        "layout_scale_about_point": single("scale", lambda p: f"{_num(p['factor'])}, about_point={_vector(p['point'])}"),
        "layout_set_color_gradient": single("set_color_by_gradient", lambda p: f"{_color(p['start_color'])}, {_color(p['end_color'])}"),
    }


GEOMETRY_OBJECT_EMITTERS = _geometry_emitters()
LAYOUT_OBJECT_EMITTERS = _layout_emitters()
from .text_compiler import TEXT_OBJECT_EMITTERS
from .plotting_compiler import PLOTTING_OBJECT_EMITTERS
from .statistics_compiler import STATISTICS_OBJECT_EMITTERS
from .network_compiler import NETWORK_OBJECT_EMITTERS
from .three_d_compiler import THREE_D_OBJECT_EMITTERS
from .algebra_compiler import ALGEBRA_OBJECT_EMITTERS
from .reactive_compiler import REACTIVE_OBJECT_EMITTERS
from .physics_compiler import PHYSICS_OBJECT_EMITTERS

OBJECT_EMITTERS: dict[str, ObjectEmitter] = {
    **GEOMETRY_OBJECT_EMITTERS, **LAYOUT_OBJECT_EMITTERS, **TEXT_OBJECT_EMITTERS,
    **PLOTTING_OBJECT_EMITTERS, **STATISTICS_OBJECT_EMITTERS, **NETWORK_OBJECT_EMITTERS,
    **THREE_D_OBJECT_EMITTERS, **ALGEBRA_OBJECT_EMITTERS, **REACTIVE_OBJECT_EMITTERS, **PHYSICS_OBJECT_EMITTERS,
}
