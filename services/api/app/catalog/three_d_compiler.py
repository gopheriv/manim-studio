from __future__ import annotations

from typing import Any

from .compiler import ObjectEmitter, _color, _input_id, _num, _var
from .plotting_compiler import _expression


def _axes(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    ranges = ", ".join(f"{axis}_range=[{_num(p[f'{axis}_min'])}, {_num(p[f'{axis}_max'])}, 1]" for axis in "xyz")
    lengths = ", ".join(f"{axis}_length={_num(p[f'{axis}_length'])}" for axis in "xyz")
    return f"ThreeDAxes({ranges}, {lengths}, axis_config={{'color': {_color(p['color'])}}})"


def _axis_point(axes: str, coordinates: list[float]) -> str:
    return f"{axes}.c2p({', '.join(_num(value) for value in coordinates)})"


def _point(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes = _var(_input_id(inputs, "axes"))
    return f"Dot3D({_axis_point(axes, p['point'])}, radius={_num(p['radius'])}, color={_color(p['color'])})"


def _segment(p: dict[str, Any], inputs: dict[str, str | list[str]], *, arrow: bool) -> str:
    axes = _var(_input_id(inputs, "axes"))
    start, end = (_axis_point(axes, p[key]) for key in ("start", "end"))
    shape = "Arrow3D" if arrow else "Line3D"
    extra = "height=0.20, base_radius=0.075, " if arrow else ""
    return f"{shape}({start}, {end}, {extra}thickness={_num(p.get('thickness', 0.028))}, resolution=12, color={_color(p['color'])})"


def _vector_components(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    vector = _var(_input_id(inputs, "vector"))
    colors = ", ".join(_color(p[f"{axis}_color"]) for axis in "xyz")
    points = "[_a, np.array([_b[0], _a[1], _a[2]]), np.array([_b[0], _b[1], _a[2]]), _b]"
    lines = (f"VGroup(*(Line(_s, _t, color=_c, stroke_width=4) "
             f"for _s, _t, _c in zip(_points, _points[1:], ({colors})) if not np.allclose(_s, _t)))")
    return f"(lambda _a, _b: (lambda _points: {lines})({points}))({vector}.get_start(), {vector}.get_end())"


def _grid_slice(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, color = _var(_input_id(inputs, "axes")), _color(p["color"])
    extent = int(p["extent"])
    first, second = ("xyz".index(axis) for axis in p["plane"])
    lines = []
    for direction, transverse in ((first, second), (second, first)):
        for offset in range(-extent, extent + 1):
            start = [p["level"]] * 3
            start[direction], start[transverse] = -extent, offset
            end = start.copy()
            end[direction] = extent
            lines.append(f"Line({_axis_point(axes, start)}, {_axis_point(axes, end)}, color={color}, stroke_width=1.5)")
    return f"VGroup({', '.join(lines)})"


def _project_point(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, point = (_var(_input_id(inputs, key)) for key in ("axes", "point"))
    color = _color(p["color"])
    coordinates = ", ".join(f"_coords[{index}]" if axis in p["plane"] else "0" for index, axis in enumerate("xyz"))
    mark = f"Dot3D(_projection, radius=0.10, color={color})"
    line = f"DashedLine(_position, _projection, color={color}, dash_length=0.09)"
    group = f"({mark} if np.allclose(_position, _projection) else VGroup({line}, {mark}))"
    return (f"(lambda _position: (lambda _coords: (lambda _projection: {group})({axes}.c2p({coordinates})))"
            f"({axes}.p2c(_position)))({point}.get_center())")


def _polygon(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, color = _var(_input_id(inputs, "axes")), _color(p["color"])
    points = ", ".join(_axis_point(axes, point) for point in p["vertices"])
    return f"Polygon({points}, color={color}, fill_color={color}, fill_opacity={_num(p['opacity'])})"


def _solid(p: dict[str, Any], _inputs: dict[str, str | list[str]], *, shape: str) -> str:
    color, opacity = _color(p["color"]), _num(p["opacity"])
    center = f"np.array({list(map(float, p['center']))!r})"
    if shape == "Prism":
        return f"Prism(dimensions={list(map(float, p['dimensions']))!r}, fill_color={color}, fill_opacity={opacity}).move_to({center})"
    style = (f"fill_color={color}, fill_opacity={opacity}, checkerboard_colors=False, "
             f"stroke_color={color}, stroke_width=0.45, resolution=(12, 18)")
    if shape == "Sphere":
        sphere = f"Sphere(radius=1, v_range=(0, {_num(p['polar_degrees'])} * DEGREES), {style})"
        stretched = "".join(f".stretch({_num(radius)}, {index}, about_point=ORIGIN)" for index, radius in enumerate(p["radii"]))
        return f"{sphere}{stretched}.shift({center})"
    if shape == "Cone":
        arguments = f"base_radius={_num(p['base_radius'])}, height={_num(p['height'])}, show_base={p['cap']!r}"
    elif shape == "Cylinder":
        arguments = f"radius={_num(p['radius'])}, height={_num(p['height'])}, show_ends={p['cap']!r}"
    else:
        arguments = f"major_radius={_num(p['ring_radius'])}, minor_radius={_num(p['tube_radius'])}"
    return f"{shape}({arguments}, {style}).move_to({center})"


def _parametric_curve(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes = _var(_input_id(inputs, "axes"))
    values = ", ".join(_expression(p[f"{axis}_expression"]) for axis in "xyz")
    step = (p["t_max"] - p["t_min"]) / 80
    return (f"ParametricFunction(lambda t: {axes}.c2p({values}), "
            f"t_range=({_num(p['t_min'])}, {_num(p['t_max'])}, {_num(step)}), color={_color(p['color'])})")


def _curve_label(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    curve = _var(_input_id(inputs, "curve"))
    return (f"Text({p['label']!r}, font_size=28, color={_color(p['color'])})"
            f".next_to({curve}.point_from_proportion({_num(p['fraction'])}), UP, buff=0.14)")


def _surface(p: dict[str, Any], inputs: dict[str, str | list[str]], *, height: bool) -> str:
    axes, color = _var(_input_id(inputs, "axes")), _color(p["color"])
    resolution = int(p["resolution"])
    variables, values = ("xy", f"x, y, {_expression(p['expression'])}") if height else (
        "uv", ", ".join(_expression(p[f"{axis}_expression"]) for axis in "xyz"))
    u, v = variables
    return (f"Surface(lambda {u}, {v}: {axes}.c2p({values}), "
            f"u_range=({_num(p[f'{u}_min'])}, {_num(p[f'{u}_max'])}), "
            f"v_range=({_num(p[f'{v}_min'])}, {_num(p[f'{v}_max'])}), resolution=({resolution}, {resolution}), "
            f"fill_color={color}, fill_opacity={_num(p['opacity'])}, checkerboard_colors=False, stroke_color={color}, stroke_width=0.6)")


def _tangent_plane(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    axis_id, source = p["__surface_source__"]
    axes, color = _var(axis_id), _color(p["color"])
    x, y = map(_num, p["point"])
    extent = p["extent"]
    corners = []
    for dx, dy in ((-extent, -extent), (extent, -extent), (extent, extent), (-extent, extent)):
        a, b = _num(dx), _num(dy)
        corners.append(f"{axes}.c2p({x} + {a}, {y} + {b}, _z + _dx * {a} + _dy * {b})")
    face = f"Polygon({', '.join(corners)}, color={color}, fill_color={color}, fill_opacity=0.45)"
    derivatives = (f"_f({x}, {y}), (_f({x} + 0.001, {y}) - _f({x} - 0.001, {y})) / 0.002, "
                   f"(_f({x}, {y} + 0.001) - _f({x}, {y} - 0.001)) / 0.002")
    return f"(lambda _f: (lambda _z, _dx, _dy: {face})({derivatives}))(lambda x, y: {_expression(source['expression'])})"


def _surface_mesh(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    axis_id, source = p["__surface_source__"]
    axes, color = _var(axis_id), _color(p["color"])
    function = _expression(source["expression"])
    segments = []
    for variable, fixed in (("x", "y"), ("y", "x")):
        lower, upper = source[f"{variable}_min"], source[f"{variable}_max"]
        grid = f"np.linspace({_num(source[f'{fixed}_min'])}, {_num(source[f'{fixed}_max'])}, {int(p['lines'])})"
        segments.append(f"*(ParametricFunction(lambda {variable}, {fixed}={fixed}: {axes}.c2p(x, y, {function}), "
                        f"t_range=({_num(lower)}, {_num(upper)}, {_num((upper - lower) / 32)}), "
                        f"color={color}, stroke_width=2) for {fixed} in {grid})")
    return f"VGroup({', '.join(segments)})"


THREE_D_OBJECT_EMITTERS: dict[str, ObjectEmitter] = {
    "three_d_axes": _axes,
    "three_d_point": _point,
    "three_d_line": lambda p, i: _segment(p, i, arrow=False),
    "three_d_vector": lambda p, i: _segment(p, i, arrow=True),
    "three_d_vector_components": _vector_components,
    "three_d_coordinate_grid": _grid_slice,
    "three_d_project_point": _project_point,
    "three_d_polygon_face": _polygon,
    "three_d_rectangular_prism": lambda p, i: _solid(p, i, shape="Prism"),
    "three_d_sphere": lambda p, i: _solid(p, i, shape="Sphere"),
    "three_d_cone": lambda p, i: _solid(p, i, shape="Cone"),
    "three_d_cylinder": lambda p, i: _solid(p, i, shape="Cylinder"),
    "three_d_torus": lambda p, i: _solid(p, i, shape="Torus"),
    "three_d_parametric_curve": _parametric_curve,
    "three_d_curve_label": _curve_label,
    "three_d_parametric_surface": lambda p, i: _surface(p, i, height=False),
    "three_d_height_surface": lambda p, i: _surface(p, i, height=True),
    "three_d_tangent_plane": _tangent_plane,
    "three_d_surface_mesh": _surface_mesh,
}
