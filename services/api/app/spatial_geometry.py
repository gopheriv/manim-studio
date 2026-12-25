"""3D blocks as wire models, and the camera that shows them, for Fast geometry.

The models use the measures of the ManimCE objects (catalog/three_d_compiler.py) and the camera is ManimCE's ThreeDCamera,
so a line is where the video has it. Surfaces are shown by some of their lines, without faces or light."""
from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

from .expression_values import expression_value, parse_expression
from .path_geometry import Point, text_dimensions

Point3 = tuple[float, float, float]
Line3 = list[Point3]

SPATIAL_SHAPES = frozenset({
    "three_d_axes", "three_d_point", "three_d_line", "three_d_vector", "three_d_vector_components", "three_d_coordinate_grid",
    "three_d_project_point", "three_d_polygon_face", "three_d_rectangular_prism", "three_d_sphere", "three_d_cone", "three_d_cylinder",
    "three_d_torus", "three_d_parametric_curve", "three_d_curve_label", "three_d_parametric_surface", "three_d_height_surface",
    "three_d_tangent_plane", "three_d_surface_mesh",
})
CAMERA_ACTIONS = frozenset({"camera_set_orientation", "camera_move", "camera_ambient_rotation"})
FIXED_ACTIONS = frozenset({"camera_fixed_in_frame", "camera_fixed_orientation"})
FOCAL_DISTANCE = 20.0
SURFACE_LINES = 13


@dataclass(frozen=True)
class Camera:
    phi: float = 65.0
    theta: float = -45.0
    gamma: float = 0.0
    zoom: float = 1.0

    @classmethod
    def of(cls, parameters: dict[str, Any]) -> Camera:
        return cls(*(float(parameters[key]) for key in ("phi_degrees", "theta_degrees", "roll_degrees", "zoom")))

    def towards(self, other: Camera, alpha: float) -> Camera:
        return Camera(*(a + (b - a) * alpha for a, b in zip(self._values(), other._values(), strict=True)))

    def turned(self, axis: str, degrees: float) -> Camera:
        return replace(self, **{axis: getattr(self, axis) + degrees})

    def _values(self) -> tuple[float, float, float, float]:
        return self.phi, self.theta, self.gamma, self.zoom

    def rows(self) -> tuple[Point3, Point3, Point3]:
        """Rotation about z by -theta - 90°, about x by -phi, about z by gamma, as in ThreeDCamera.generate_rotation_matrix."""
        a, b, g = math.radians(-self.theta - 90), math.radians(-self.phi), math.radians(self.gamma)
        x, y, z = (math.cos(a), -math.sin(a), 0.0), (math.sin(a), math.cos(a), 0.0), (0.0, 0.0, 1.0)
        y, z = _mix(y, z, math.cos(b), -math.sin(b)), _mix(y, z, math.sin(b), math.cos(b))
        return _mix(x, y, math.cos(g), -math.sin(g)), _mix(x, y, math.sin(g), math.cos(g)), z

    def project(self, lines: Iterable[Iterable[Point3]]) -> list[list[Point]]:
        rows = self.rows()

        def seen(point: Point3) -> Point:
            x, y, z = (row[0] * point[0] + row[1] * point[1] + row[2] * point[2] for row in rows)
            factor = self.zoom * (FOCAL_DISTANCE / (FOCAL_DISTANCE - z) if z < FOCAL_DISTANCE else 10**6)
            return x * factor, y * factor

        return [[seen(point) for point in line] for line in lines]


def _mix(first: Point3, second: Point3, a: float, b: float) -> Point3:
    return first[0] * a + second[0] * b, first[1] * a + second[1] * b, first[2] * a + second[2] * b


class _Axes:
    def __init__(self, p: dict[str, Any]) -> None:
        self.low = [float(p[f"{axis}_min"]) for axis in "xyz"]
        self.high = [float(p[f"{axis}_max"]) for axis in "xyz"]
        self.scale = [float(p[f"{axis}_length"]) / (high - low) for axis, low, high in zip("xyz", self.low, self.high, strict=True)]
        # Manim centres x and y, and puts the z axis through the origin of the other two.
        self.origin = [min(max(0.0, low), high) for low, high in zip(self.low, self.high, strict=True)]
        self.zero = [(self.low[0] + self.high[0]) / 2, (self.low[1] + self.high[1]) / 2, self.origin[2]]

    def at(self, x: float, y: float, z: float) -> Point3:
        return tuple((value - zero) * scale for value, zero, scale in zip((x, y, z), self.zero, self.scale, strict=True))  # type: ignore[return-value]

    def lines(self) -> list[Line3]:
        result: list[Line3] = []
        for axis in range(3):
            across = 1 if axis == 0 else 0

            def on(value: float, axis: int = axis) -> Point3:
                point = list(self.origin)
                point[axis] = value
                return self.at(*point)

            result.append([on(self.low[axis]), on(self.high[axis])])
            marks = range(math.ceil(self.low[axis]), math.floor(self.high[axis]) + 1)
            for mark in marks if len(marks) <= 60 else ():
                if mark == self.origin[axis]:
                    continue
                start, end = list(on(mark)), list(on(mark))
                start[across] -= .1
                end[across] += .1
                result.append([tuple(start), tuple(end)])  # type: ignore[list-item]
        return result


def _circle(center: Point3, radius: float, first: Point3, second: Point3, steps: int = 24) -> Line3:
    return [tuple(c + radius * (math.cos(math.tau * i / steps) * a + math.sin(math.tau * i / steps) * b)  # type: ignore[misc]
                  for c, a, b in zip(center, first, second, strict=True)) for i in range(steps + 1)]


X, Y, Z = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)


def _ball(center: Point3, radius: float) -> list[Line3]:
    return [_circle(center, radius, first, second, 12) for first, second in ((X, Y), (X, Z), (Y, Z))]


def _arrow(start: Point3, end: Point3) -> list[Line3]:
    length = math.dist(start, end)
    if length < 1e-9:
        return []
    along = tuple((b - a) / length for a, b in zip(start, end, strict=True))
    helper = Z if abs(along[2]) < .9 else X
    side = _cross(along, helper)
    size = math.hypot(*side)
    side = tuple(value / size for value in side)
    base = tuple(b - .2 * a for b, a in zip(end, along, strict=True))
    ring = _circle(base, .075, side, _cross(along, side), 12)
    return [[start, end], ring, *([ring[index], end] for index in (0, 3, 6, 9))]


def _cross(a: Any, b: Any) -> Any:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _grid(surface: Any, u: tuple[float, float], v: tuple[float, float], lines: tuple[int, int], steps: int = 24) -> list[Line3]:
    def between(ends: tuple[float, float], count: int) -> list[float]:
        return [ends[0] + (ends[1] - ends[0]) * i / count for i in range(count + 1)]

    return [*([surface(a, b) for b in between(v, steps)] for a in between(u, lines[0])),
            *([surface(a, b) for a in between(u, steps)] for b in between(v, lines[1]))]


def _function(p: dict[str, Any], names: str, keys: tuple[str, ...]) -> Any:
    trees = [parse_expression(p[key], set(names)) for key in keys]
    return lambda *values: [expression_value(tree, dict(zip(names, values, strict=True))) for tree in trees]


def _solid(kind: str, p: dict[str, Any]) -> list[Line3]:
    cx, cy, cz = (float(value) for value in p["center"])
    full = (0.0, math.tau)
    if kind == "three_d_rectangular_prism":
        a, b, c = (float(value) / 2 for value in p["dimensions"])
        corner = lambda x, y, z: (cx + x * a, cy + y * b, cz + z * c)
        signs = ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))
        return [*([corner(x, y, z) for x, y in signs] for z in (-1, 1)), *([corner(x, y, -1), corner(x, y, 1)] for x, y in signs[:4])]
    if kind == "three_d_sphere":
        a, b, c = (float(value) for value in p["radii"])
        return _grid(lambda u, v: (cx + a * math.cos(u) * math.sin(v), cy + b * math.sin(u) * math.sin(v), cz - c * math.cos(v)),
                     full, (0.0, math.radians(p["polar_degrees"])), (12, 8))
    if kind == "three_d_torus":
        big, small = float(p["ring_radius"]), float(p["tube_radius"])
        return _grid(lambda u, v: (cx + (big - small * math.cos(v)) * math.cos(u), cy + (big - small * math.cos(v)) * math.sin(u), cz - small * math.sin(v)),
                     full, full, (16, 8), 32)
    half = float(p["height"]) / 2
    top, bottom = (0.0, float(p["base_radius"])) if kind == "three_d_cone" else (float(p["radius"]),) * 2
    around = lambda radius, z: _circle((cx, cy, cz + z), radius, X, Y, 32)
    sides = [[(cx + bottom * math.cos(a), cy + bottom * math.sin(a), cz - half), (cx + top * math.cos(a), cy + top * math.sin(a), cz + half)]
             for a in (math.tau * i / 12 for i in range(12))]
    return [*(around(bottom + (top - bottom) * i / 4, -half + i * half / 2) for i in range(5) if bottom + (top - bottom) * i / 4 > 0), *sides]


def _on_axes(kind: str, p: dict[str, Any], related: dict[str, Any]) -> list[Line3]:
    axes = _Axes(related["axes"]["parameters"])
    if kind == "three_d_point":
        return _ball(axes.at(*p["point"]), float(p["radius"]))
    if kind == "three_d_line":
        return [[axes.at(*p["start"]), axes.at(*p["end"])]]
    if kind == "three_d_vector":
        return _arrow(axes.at(*p["start"]), axes.at(*p["end"]))
    if kind == "three_d_polygon_face":
        points = [axes.at(*point) for point in p["vertices"]]
        return [[*points, points[0]]]
    if kind == "three_d_coordinate_grid":
        extent = int(p["extent"])
        first, second = ("xyz".index(axis) for axis in p["plane"])
        lines = []
        for direction, transverse in ((first, second), (second, first)):
            for offset in range(-extent, extent + 1):
                start = [float(p["level"])] * 3
                start[direction], start[transverse] = -extent, offset
                end = start.copy()
                end[direction] = extent
                lines.append([axes.at(*start), axes.at(*end)])
        return lines
    if kind == "three_d_project_point":
        point = related["point"]["parameters"]["point"]
        source = _Axes(related["point"]["related"]["axes"]["parameters"]).at(*point)
        coordinates = [value / scale + zero for value, scale, zero in zip(source, axes.scale, axes.zero, strict=True)]
        mark = axes.at(*(value if axis in p["plane"] else 0.0 for axis, value in zip("xyz", coordinates, strict=True)))
        dashes = max(round(math.dist(source, mark) / .18), 1)
        way = lambda part: tuple(a + (b - a) * part for a, b in zip(source, mark, strict=True))
        return [*([way(i / dashes), way((i + .5) / dashes)] for i in range(dashes)), *_ball(mark, .1)]
    if kind == "three_d_parametric_curve":
        value = _function(p, "t", ("x_expression", "y_expression", "z_expression"))
        low, high = float(p["t_min"]), float(p["t_max"])
        return [[axes.at(*value(low + (high - low) * i / 80)) for i in range(81)]]
    if kind == "three_d_height_surface":
        height = _function(p, "xy", ("expression",))
        surface, names = (lambda x, y: axes.at(x, y, height(x, y)[0])), "xy"
    else:
        value = _function(p, "uv", ("x_expression", "y_expression", "z_expression"))
        surface, names = (lambda u, v: axes.at(*value(u, v))), "uv"
    count = min(int(p["resolution"]), SURFACE_LINES - 1)
    return _grid(surface, *((float(p[f"{name}_min"]), float(p[f"{name}_max"])) for name in names), (count, count))  # type: ignore[arg-type]


def _on_surface(kind: str, p: dict[str, Any], surface: dict[str, Any]) -> list[Line3]:
    axes, source = _Axes(surface["related"]["axes"]["parameters"]), surface["parameters"]
    height = _function(source, "xy", ("expression",))
    if kind == "three_d_surface_mesh":
        ends = (float(source["x_min"]), float(source["x_max"])), (float(source["y_min"]), float(source["y_max"]))
        count = max(int(p["lines"]) - 1, 1)
        return _grid(lambda x, y: axes.at(x, y, height(x, y)[0]), *ends, (count, count), 32)
    x, y, extent, step = float(p["point"][0]), float(p["point"][1]), float(p["extent"]), .001
    z = height(x, y)[0]
    dx = (height(x + step, y)[0] - height(x - step, y)[0]) / (2 * step)
    dy = (height(x, y + step)[0] - height(x, y - step)[0]) / (2 * step)
    corners = [axes.at(x + a, y + b, z + dx * a + dy * b) for a, b in ((-extent, -extent), (extent, -extent), (extent, extent), (-extent, extent))]
    return [[*corners, corners[0]]]


def _legs(vector: dict[str, Any]) -> list[Line3]:
    axes, p = _Axes(vector["related"]["axes"]["parameters"]), vector["parameters"]
    a, b = axes.at(*p["start"]), axes.at(*p["end"])
    points = [a, (b[0], a[1], a[2]), (b[0], b[1], a[2]), b]
    return [[start, end] for start, end in zip(points, points[1:], strict=False) if math.dist(start, end) > 1e-8]


def _label(p: dict[str, Any], curve: dict[str, Any]) -> list[Line3]:
    line = _on_axes("three_d_parametric_curve", curve["parameters"], curve["related"])[0]
    lengths = [math.dist(a, b) for a, b in zip(line, line[1:], strict=False)]
    left = float(p["fraction"]) * sum(lengths)
    point = line[-1]
    for index, length in enumerate(lengths):
        if left <= length:
            part = left / length if length else 0.0
            point = tuple(a + (b - a) * part for a, b in zip(line[index], line[index + 1], strict=True))  # type: ignore[assignment]
            break
        left -= length
    width, height = text_dimensions("text", {"text": p["label"], "font_size": 28})
    x, y, z = point[0] - width / 2, point[1] + .14, point[2]
    return [[(x, y, z), (x + width, y, z), (x + width, y + height, z), (x, y + height, z), (x, y, z)]]


@lru_cache(maxsize=256)
def _model(kind: str, described: str) -> tuple[tuple[Point3, ...], ...]:
    """One block's lines. A surface takes hundreds of evaluations, and the playhead does not change it."""
    item = json.loads(described)
    p, related = item["parameters"], item["related"]
    if kind == "three_d_axes":
        lines = _Axes(p).lines()
    elif kind == "three_d_vector_components":
        lines = _legs(related["vector"])
    elif kind == "three_d_curve_label":
        lines = _label(p, related["curve"])
    elif "surface" in related:
        lines = _on_surface(kind, p, related["surface"])
    elif "axes" in related:
        lines = _on_axes(kind, p, related)
    else:
        lines = _solid(kind, p)
    return tuple(tuple(line) for line in lines)


def spatial_model(kind: str, description: dict[str, Any]) -> list[Line3]:
    """`description` is {"parameters", "related": {port: description}} of the block and of the blocks it is made from."""
    return [list(line) for line in _model(kind, json.dumps(description, sort_keys=True))]


def spatial_look(kind: str, p: dict[str, Any]) -> tuple[str, float, float, bool]:
    """Colour, fill, line opacity and whether the lines are closed."""
    if kind == "three_d_vector_components":
        return str(p["x_color"]), 0.0, 1.0, False
    if kind == "three_d_polygon_face":
        return str(p["color"]), float(p["opacity"]), 1.0, True
    if kind == "three_d_tangent_plane":
        return str(p["color"]), .45, 1.0, True
    # Many thin lines at full strength would hide what stands behind them.
    return str(p["color"]), 0.0, .35 + .65 * (1 - float(p["opacity"])) if "opacity" in p else 1.0, False
