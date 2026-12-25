"""Shapes that Fast geometry works out from a block's parameters and from the shapes it is made of.

Each function does what the ManimCE call of the same block does (catalog/compiler.py). `tests/test_shape_geometry.py`
builds every one of them with ManimCE and compares the result."""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from .path_geometry import Bounds, Point, arrow_paths, brace_paths, trim_paths

Path = list[Point]


class Source(Protocol):
    paths: list[Path]
    closed: bool
    fill: float
    stroke: float
    color: str
    fidelity: Any

    def bounds(self) -> Bounds: ...


@dataclass
class Shape:
    paths: list[Path]
    closed: bool = False
    fill: float = 0.0
    stroke: float = 1.0
    color: str | None = None
    fidelity: str = "exact"
    metadata: dict[str, Any] = field(default_factory=dict)


Inputs = dict[str, list[Source]]
DIRECTIONS: dict[str, Point] = {
    "up": (0, 1), "down": (0, -1), "left": (-1, 0), "right": (1, 0),
    "upper_left": (-1, 1), "upper_right": (1, 1), "lower_left": (-1, -1), "lower_right": (1, -1),
}
EDGE_ALIGNED = 1e-9


def _bounds(paths: list[Path]) -> Bounds:
    points = [point for path in paths for point in path]
    if not points:
        return 0.0, 0.0, 0.0, 0.0
    return min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)


def _center(box: Bounds) -> Point:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _edge(box: Bounds, direction: Point) -> Point:
    """Manim's critical point: the side, corner or middle of the box in this direction."""
    x, y = _center(box)
    side = lambda value, low, middle, high: high if value > EDGE_ALIGNED else low if value < -EDGE_ALIGNED else middle
    return side(direction[0], box[0], x, box[2]), side(direction[1], box[1], y, box[3])


def _arc(center: Point, radius: float, start: float, angle: float, steps: int = 64) -> Path:
    return [(center[0] + radius * math.cos(start + angle * i / steps), center[1] + radius * math.sin(start + angle * i / steps))
            for i in range(steps + 1)]


def _cubic(points: Sequence[Point], steps: int = 48) -> Path:
    a, b, c, d = points
    result = []
    for i in range(steps + 1):
        t = i / steps
        u = 1 - t
        weights = u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3
        result.append((sum(w * p[0] for w, p in zip(weights, (a, b, c, d), strict=True)),
                       sum(w * p[1] for w, p in zip(weights, (a, b, c, d), strict=True))))
    return result


def _xy(value: Any) -> Point:
    return float(value[0]), float(value[1])


def _arc_between(start: Point, end: Point, angle: float) -> Path:
    if abs(angle) < 1e-9:
        return [start, end]
    chord = math.dist(start, end)
    radius = chord / (2 * math.sin(abs(angle) / 2))
    middle = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
    along = (end[0] - start[0]) / chord, (end[1] - start[1]) / chord
    # The centre is left of the way from start to end when the arc turns left.
    height = radius * math.cos(angle / 2) * (1 if angle > 0 else -1)
    center = middle[0] - along[1] * height, middle[1] + along[0] * height
    return _arc(center, abs(radius), math.atan2(start[1] - center[1], start[0] - center[0]), angle)


def _similar(start: Point, end: Point, new_start: Point, new_end: Point) -> Callable[[Point], Point]:
    """The turn and scaling that takes one pair of points to another, as Manim's put_start_and_end_on does it."""
    old, new = complex(end[0] - start[0], end[1] - start[1]), complex(new_end[0] - new_start[0], new_end[1] - new_start[1])
    factor = new / old if abs(old) > 1e-9 else 1

    def move(point: Point) -> Point:
        value = factor * complex(point[0] - start[0], point[1] - start[1])
        return new_start[0] + value.real, new_start[1] + value.imag

    return move


def _with_tip(path: Path, size: float = .35) -> tuple[Path, Path]:
    """The path and the triangle at its end. Manim keeps the shape of the path and shrinks it to end at the tip's base."""
    end, before = path[-1], path[-2]
    away = math.dist(before, end) or 1.0
    ux, uy = (end[0] - before[0]) / away, (end[1] - before[1]) / away
    base = end[0] - ux * size, end[1] - uy * size
    move = _similar(path[0], end, path[0], base)
    return [move(point) for point in path], [end, (base[0] - uy * size / 2, base[1] + ux * size / 2), (base[0] + uy * size / 2, base[1] - ux * size / 2), end]


def _smooth(points: list[Point], steps: int = 16) -> Path:
    """The curve Manim draws through points: cubic pieces whose first and second derivatives agree where they meet."""
    if len(points) < 3:
        return points
    count = len(points) - 1
    # Handles from the natural cubic spline, one tridiagonal system for each coordinate.
    handles = []
    for axis in (0, 1):
        q = [point[axis] for point in points]
        low, main, high = [0.0] + [1.0] * (count - 2) + [2.0], [2.0] + [4.0] * (count - 2) + [7.0], [1.0] * (count - 1) + [0.0]
        right = [q[0] + 2 * q[1]] + [4 * q[i] + 2 * q[i + 1] for i in range(1, count - 1)] + [8 * q[count - 1] + q[count]]
        for i in range(1, count):
            factor = low[i] / main[i - 1]
            main[i] -= factor * high[i - 1]
            right[i] -= factor * right[i - 1]
        first = [0.0] * count
        first[-1] = right[-1] / main[-1]
        for i in range(count - 2, -1, -1):
            first[i] = (right[i] - high[i] * first[i + 1]) / main[i]
        second = [2 * q[i + 1] - first[i + 1] for i in range(count - 1)] + [(q[count] + first[-1]) / 2]
        handles.append((first, second))
    result: Path = [points[0]]
    for i in range(count):
        piece = points[i], (handles[0][0][i], handles[1][0][i]), (handles[0][1][i], handles[1][1][i]), points[i + 1]
        result += _cubic(piece, steps)[1:]
    return result


def _dashed(path: Path, count: int, ratio: float) -> list[Path]:
    # Dashes and gaps share the length; an open curve ends with a dash.
    full = 1 / (count - 1 + ratio) if count > 1 else 1.0
    dashes = []
    for index in range(count):
        dashes += trim_paths([path], False, index * full, min(1.0, (index + ratio) * full))
    return dashes


def _geometry(kind: str, p: dict[str, Any], _inputs: Inputs) -> Shape | None:
    if kind == "cubic_bezier":
        return Shape([_cubic([_xy(point) for point in p["points"]])])
    if kind == "quadratic_bezier":
        a, b, c = (_xy(point) for point in p["points"])
        third = lambda end: (end[0] + 2 / 3 * (b[0] - end[0]), end[1] + 2 / 3 * (b[1] - end[1]))
        return Shape([_cubic([a, third(a), third(c), c])])
    if kind == "smooth_path":
        return Shape([_smooth([_xy(point) for point in p["points"]])])
    if kind == "arc_between_points":
        return Shape([_arc_between(_xy(p["start"]), _xy(p["end"]), p["angle"])])
    if kind in {"curved_arrow", "curved_double_arrow"}:
        line, tip = _with_tip(_arc_between(_xy(p["start"]), _xy(p["end"]), p["angle"]))
        if kind == "curved_arrow":
            return Shape([line, tip])
        # The second tip shrinks the arrow made so far, first tip included, towards the first tip's point.
        _, other = _with_tip(line[::-1])
        base = (other[1][0] + other[2][0]) / 2, (other[1][1] + other[2][1]) / 2
        move = _similar(line[0], tip[0], base, tip[0])
        return Shape([[move(point) for point in line], [move(point) for point in tip], other])
    if kind == "dashed_arrow":
        shaft, *tips = arrow_paths(_xy(p["start"]), _xy(p["end"]))
        return Shape([*_dashed(shaft, int(p["dash_count"]), p["dashed_ratio"]), *tips], fidelity="approximate")
    if kind == "endpoint_brace":
        (x1, y1), (x2, y2) = _xy(p["start"]), _xy(p["end"])
        return Shape(brace_paths((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), p["direction"]), fidelity="approximate")
    return None


Affine = tuple[float, float, float, float, float, float]


def _apply(source: Source, matrix: Affine, **changes: Any) -> Shape:
    a, b, c, d, x, y = matrix
    values = {"closed": source.closed, "fill": source.fill, "stroke": source.stroke, "color": source.color, "fidelity": source.fidelity, **changes}
    return Shape([[(a * px + b * py + x, c * px + d * py + y) for px, py in path] for path in source.paths], **values)


def _about(point: Point, a: float, b: float, c: float, d: float) -> Affine:
    x, y = point
    return a, b, c, d, x - a * x - b * y, y - c * x - d * y


def _to(source: Bounds, target: Point, anchor: Point = (0, 0)) -> Affine:
    x, y = _edge(source, anchor)
    return 1, 0, 0, 1, target[0] - x, target[1] - y


def _beside(source: Bounds, target: Bounds, direction: Point, buff: float) -> Affine:
    x, y = _edge(target, direction)
    return _to(source, (x + direction[0] * buff, y + direction[1] * buff), (-direction[0], -direction[1]))


def _group(shapes: list[Shape]) -> Shape:
    first = shapes[0]
    exact = all(shape.fidelity == "exact" for shape in shapes)
    return Shape([path for shape in shapes for path in shape.paths], all(shape.closed for shape in shapes), first.fill, first.stroke, first.color,
                 "exact" if exact and len({(shape.color, shape.fill) for shape in shapes}) == 1 else "approximate")


def _arranged(kind: str, p: dict[str, Any], members: list[Source]) -> Shape:
    boxes = [member.bounds() for member in members]
    moves: list[Affine] = [(1, 0, 0, 1, 0, 0)] * len(members)
    if kind == "layout_arrange":
        direction = DIRECTIONS[p["direction"]]
        for index in range(1, len(members)):
            moves[index] = _beside(boxes[index], boxes[index - 1], direction, p["buff"])
            _, _, _, _, x, y = moves[index]
            left, bottom, right, top = boxes[index]
            boxes[index] = left + x, bottom + y, right + x, top + y
        middle = (0.0, 0.0)
    else:
        rows, cols = int(p["rows"]), int(p["cols"])
        middle = _center(_bounds([path for member in members for path in member.paths]))
        widths = [max((box[2] - box[0] for box in boxes[column::cols]), default=0.0) for column in range(cols)]
        heights = [max((box[3] - box[1] for box in boxes[row * cols:(row + 1) * cols]), default=0.0) for row in range(rows)]
        for index, box in enumerate(boxes):
            row, column = divmod(index, cols)
            x = sum(widths[:column]) + column * p["buff_x"] + widths[column] / 2
            y = -(sum(heights[:row]) + row * p["buff_y"] + heights[row] / 2)
            moves[index] = _to(box, (x, y))
        whole = sum(widths) + (cols - 1) * p["buff_x"], sum(heights) + (rows - 1) * p["buff_y"]
        moves = [(1, 0, 0, 1, move[4] + middle[0] - whole[0] / 2, move[5] + middle[1] + whole[1] / 2) for move in moves]
        return _group([_apply(member, move) for member, move in zip(members, moves, strict=True)])
    placed = [_apply(member, move) for member, move in zip(members, moves, strict=True)]
    x, y = _center(_bounds([path for shape in placed for path in shape.paths]))
    return _group([_apply(shape, (1, 0, 0, 1, middle[0] - x, middle[1] - y)) for shape in placed])  # type: ignore[arg-type]


def _layout(kind: str, p: dict[str, Any], inputs: Inputs, frame: Point) -> Shape | None:
    if kind in {"layout_arrange", "layout_arrange_grid"}:
        return _arranged(kind, p, inputs.get("objects", [])) if inputs.get("objects") else None
    if not inputs.get("object"):
        return None
    source = inputs["object"][0]
    box = source.bounds()
    x, y = _center(box)
    width, height = box[2] - box[0], box[3] - box[1]
    target = inputs["target"][0].bounds() if inputs.get("target") else box
    same: Affine = (1, 0, 0, 1, 0, 0)

    def sized(sx: float, sy: float) -> Affine:
        return _about((x, y), sx, 0, 0, sy)

    def ratio(wanted: float, now: float) -> float:
        return wanted / now if now > 1e-9 else 1.0

    def turned(angle: float, about: Point) -> Affine:
        return _about(about, math.cos(angle), -math.sin(angle), math.sin(angle), math.cos(angle))

    def edge(direction: Point) -> Affine:
        to = [value * (half - p["buff"]) for value, half in zip(direction, frame, strict=True)]
        here = _edge(box, direction)
        return 1, 0, 0, 1, (to[0] - here[0]) if direction[0] else 0.0, (to[1] - here[1]) if direction[1] else 0.0

    def aligned() -> Affine:
        direction = DIRECTIONS[p["direction"]]
        here, there = _edge(box, direction), _edge(target, direction)
        return 1, 0, 0, 1, (there[0] - here[0]) if direction[0] else 0.0, (there[1] - here[1]) if direction[1] else 0.0

    fit = min(1.0, ratio(p.get("max_width", width), width), ratio(p.get("max_height", height), height)) if kind == "layout_fit_frame" else 1.0
    moves: dict[str, Callable[[], Affine]] = {
        "layout_next_to": lambda: _beside(box, target, DIRECTIONS[p["direction"]], p["buff"]),
        "layout_align_to": aligned,
        "layout_to_edge": lambda: edge(DIRECTIONS[p["direction"]]),
        "layout_to_corner": lambda: edge(DIRECTIONS[p["direction"]]),
        "layout_center": lambda: (1, 0, 0, 1, -x, -y),
        "layout_match_width": lambda: sized(*[ratio(target[2] - target[0], width)] * 2),
        "layout_match_height": lambda: sized(*[ratio(target[3] - target[1], height)] * 2),
        "layout_match_x": lambda: (1, 0, 0, 1, _center(target)[0] - x, 0),
        "layout_match_y": lambda: (1, 0, 0, 1, 0, _center(target)[1] - y),
        "layout_fit_frame": lambda: sized(fit, fit),
        "layout_flip": lambda: sized(-1, 1) if p["axis"] == "horizontal" else sized(1, -1),
        "layout_stretch": lambda: {"vertical": sized(p["factor"], 1), "horizontal": sized(1, p["factor"])}.get(p["axis"], same),
        "layout_stretch_width": lambda: sized(ratio(p["width"], width), 1),
        "layout_stretch_height": lambda: sized(1, ratio(p["height"], height)),
        "layout_rotate_about_point": lambda: turned(p["angle"], _xy(p["point"])),
        "layout_scale_about_point": lambda: _about(_xy(p["point"]), p["factor"], 0, 0, p["factor"]),
    }
    if kind in moves:
        return _apply(source, moves[kind]())
    styles: dict[str, Callable[[], dict[str, Any]]] = {
        "layout_set_fill": lambda: {"color": p["color"], "fill": p["opacity"]},
        "layout_set_stroke": lambda: {"color": p["color"], "stroke": p["opacity"]},
        "layout_set_color": lambda: {"color": p["color"]},
        "layout_set_opacity": lambda: {"fill": p["opacity"], "stroke": p["opacity"]},
        "layout_set_color_gradient": lambda: {"color": p["start_color"], "fidelity": "approximate"},
        "layout_set_sheen": lambda: {"fidelity": "approximate"},
        "layout_set_z_index": dict, "layout_set_depth": dict, "layout_set_shade_in_3d": dict, "layout_copy": dict, "layout_reverse_points": dict,
    }
    return _apply(source, same, **styles[kind]()) if kind in styles else None


GEOMETRY_SHAPES = frozenset({"cubic_bezier", "quadratic_bezier", "smooth_path", "arc_between_points", "curved_arrow",
                             "curved_double_arrow", "dashed_arrow", "endpoint_brace"})
LAYOUT_SHAPES = frozenset({
    "layout_arrange", "layout_arrange_grid", "layout_next_to", "layout_align_to", "layout_to_edge", "layout_to_corner", "layout_center",
    "layout_match_width", "layout_match_height", "layout_match_x", "layout_match_y", "layout_fit_frame", "layout_flip", "layout_stretch",
    "layout_stretch_width", "layout_stretch_height", "layout_rotate_about_point", "layout_scale_about_point", "layout_set_fill",
    "layout_set_stroke", "layout_set_color", "layout_set_opacity", "layout_set_color_gradient", "layout_set_sheen", "layout_set_z_index",
    "layout_set_depth", "layout_set_shade_in_3d", "layout_copy", "layout_reverse_points",
})
DERIVED_SHAPES = GEOMETRY_SHAPES | LAYOUT_SHAPES
APPROXIMATE_DERIVED = frozenset({"dashed_arrow", "endpoint_brace", "layout_set_color_gradient", "layout_set_sheen"})


def derived_shape(kind: str, p: dict[str, Any], inputs: Inputs, frame: Point) -> Shape | None:
    """`frame` is half the width and half the height of the picture. None when a needed input has no shape."""
    return _layout(kind, p, inputs, frame) if kind in LAYOUT_SHAPES else _geometry(kind, p, inputs)
