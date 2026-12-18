"""Time-addressable geometry for the supported Cairo scene subset."""
from __future__ import annotations

import ast
import cmath
import hashlib
import math
import re
from bisect import bisect_right
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from struct import Struct
from threading import Lock
from typing import Any, Literal

from pydantic import Field

from .analytic_motion import VALUE_KINDS, analytic_path
from .catalog.animation import ANIMATION_GROUP_KINDS
from .ir import AnimationSceneIR, IREvent
from .registry import ANALYTIC_PATH_KINDS as PATH_KINDS
from .registry import COMPONENT_BY_ID
from .schemas import StrictModel, preset_pixel_dimensions
from .temporal import event_end
from .verification.safe_expression import parse_expression as _validate_expression

Point = tuple[float, float]
Bounds = tuple[float, float, float, float]
FramePlacement = Literal["hidden", "inside", "crossing", "outside"]
ObjectFidelity = Literal["exact", "approximate", "frozen", "unavailable"]

_FUNCTIONS = {name: getattr(math, name) for name in ("sin", "cos", "tan", "exp", "log", "sqrt")}
_FUNCTIONS["abs"] = abs
_COMPLEX_FUNCTIONS = {name: getattr(cmath, name) for name in ("sin", "cos", "tan", "exp", "log", "sqrt")}
_COMPLEX_FUNCTIONS["abs"] = abs

_TRACKER_KINDS = {"scalar_tracker", "binding_tracker_expression"}
_DATA_VALUE_KINDS = (
    _TRACKER_KINDS
    | VALUE_KINDS
    | {"algebra_vector_value", "algebra_matrix_value", "mechanics_net_force"}
)
_EXACT_SHAPES = {
    "circle",
    "dot",
    "ellipse",
    "square",
    "rectangle",
    "triangle",
    "regular_polygon",
    "star",
    "polygon",
    "line",
    "dashed_line",
    "arrow",
    "vector",
    "double_arrow",
    "arc",
    "annulus",
    "sector",
    "annular_sector",
    "axes",
    "number_plane",
    "function_graph",
    "point_on_graph",
    "tangent_line",
    "plot_tangent_at_x",
    "reactive_secant",
    "plot_riemann_rectangles",
    "binding_riemann_rectangles",
    "binding_area_under_curve",
    "binding_parametric_point",
    "binding_trace_path",
    "brace",
    "surrounding_rectangle",
    "group",
    "basis_scene",
    "algebra_project_vector",
    "statistics_histogram",
}
_APPROXIMATE_SHAPES = {
    "text",
    "formula",
    "math_terms",
    "text_decimal_number",
    "binding_decimal_readout",
    "text_highlight_term",
    "text_title",
    "text_point_label",
    "text_coordinate_label",
    "matrix",
    "algebra_matrix_inverse",
    "mechanics_force_diagram",
    "mechanics_quantity_arrow",
    "network_graph",
    "network_breadth_first",
}
_SHAPES = _EXACT_SHAPES | _APPROXIMATE_SHAPES
_LIVE_AXES_DEPENDENTS = {
    "point_on_graph",
    "reactive_secant",
    "binding_riemann_rectangles",
    "binding_area_under_curve",
    "binding_parametric_point",
}
_INTRODUCERS = {
    "fade_in",
    "create",
    "write",
    "grow",
    "motion_draw_border_then_fill",
    "motion_grow_arrow",
}
_REMOVERS = {"fade_out", "uncreate"}
_TRANSFORMS = {"transform", "replacement_transform", "transform_matching_tex"}
_REPLACERS = {"replacement_transform", "transform_matching_tex"}
_ACTIONS = {
    "shift",
    "move_to",
    "rotate",
    "scale",
    "fade_in",
    "fade_out",
    "create",
    "uncreate",
    "write",
    "grow",
    "motion_draw_border_then_fill",
    "motion_grow_arrow",
    "motion_animate_style",
    "motion_apply_pointwise_function",
    "motion_apply_complex_function",
    "transform",
    "replacement_transform",
    "transform_matching_tex",
    "indicate",
    "circumscribe",
    "apply_matrix",
    "animate_tracker",
    "move_along_path",
    "wait",
    *ANIMATION_GROUP_KINDS,
}
_HIGHLIGHT_GOLD = "#f7d046"


class EvaluationWarning(StrictModel):
    node_id: str = Field(alias="nodeId")
    operation: str
    category: Literal["stateful", "unsupported"]
    message: str


class EvaluatedObject(StrictModel):
    node_id: str = Field(alias="nodeId")
    paths: list[list[Point]]
    closed: bool
    position: Point
    transform: tuple[float, float, float, float, float, float]
    bounds: Bounds
    color: str
    fill_opacity: float = Field(alias="fillOpacity")
    stroke_opacity: float = Field(alias="strokeOpacity")
    visible: bool
    frame_placement: FramePlacement = Field(alias="framePlacement")
    fidelity: ObjectFidelity = "exact"


class EvaluatedScene(StrictModel):
    mode: Literal["approximate"] = "approximate"
    evaluator_version: Literal["1"] = Field(default="1", alias="evaluatorVersion")
    supported: bool
    partial: bool = False
    time: float
    duration: float
    ir_digest: str = Field(alias="irDigest")
    frame_width: float = Field(alias="frameWidth")
    frame_height: float = Field(alias="frameHeight")
    background: str
    objects: list[EvaluatedObject]
    warnings: list[EvaluationWarning]


@dataclass(frozen=True)
class _ScheduledAction:
    node_id: str
    kind: str
    start: float
    duration: float
    easing: str


@dataclass
class _Geometry:
    paths: list[list[Point]]
    closed: bool = False
    fill: float = 0.0
    stroke: float = 1.0
    color: str = "#58a6ff"
    affine: tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    fidelity: ObjectFidelity = "exact"
    base_fill: float | None = None
    base_stroke: float | None = None
    term_boxes: list[Bounds] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.base_fill is None:
            self.base_fill = self.fill
        if self.base_stroke is None:
            self.base_stroke = self.stroke

    def clone(self) -> _Geometry:
        return _Geometry(
            paths=[[pt for pt in path] for path in self.paths],
            closed=self.closed,
            fill=self.fill,
            stroke=self.stroke,
            color=self.color,
            affine=self.affine,
            fidelity=self.fidelity,
            base_fill=self.base_fill,
            base_stroke=self.base_stroke,
            term_boxes=list(self.term_boxes) if self.term_boxes is not None else None,
            metadata=dict(self.metadata),
        )

    def bounds(self) -> Bounds:
        points = [point for path in self.paths for point in path]
        if not points:
            return (0.0, 0.0, 0.0, 0.0)
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        return min(xs), min(ys), max(xs), max(ys)

    def center(self) -> Point:
        left, bottom, right, top = self.bounds()
        return (left + right) / 2.0, (bottom + top) / 2.0

    def transform(self, matrix: tuple[float, float, float, float], offset: Point = (0.0, 0.0)) -> None:
        a, b, c, d = matrix
        ox, oy = offset
        old_a, old_b, old_c, old_d, old_x, old_y = self.affine
        self.affine = (
            a * old_a + b * old_c,
            a * old_b + b * old_d,
            c * old_a + d * old_c,
            c * old_b + d * old_d,
            a * old_x + b * old_y + ox,
            c * old_x + d * old_y + oy,
        )
        self.paths = [[(a * x + b * y + ox, c * x + d * y + oy) for x, y in path] for path in self.paths]


def _expression(tree: ast.Expression, values: dict[str, float]) -> float:
    def value(node: ast.expr) -> float:
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.UnaryOp):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.Call):
            return _FUNCTIONS[node.func.id](value(node.args[0]))
        left, right = value(node.left), value(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Mod):
            return left % right
        return left ** right

    result = value(tree.body)
    if not isinstance(result, (int, float)) or not math.isfinite(result) or abs(result) > 10**6:
        raise ValueError("The expression exceeds approximate preview's finite coordinate range.")
    return float(result)


def _bounded_expression(tree: ast.Expression, values: dict[str, float]) -> float:
    try:
        result = _expression(tree, values)
    except (ValueError, ArithmeticError):
        return 0.0
    return max(-100.0, min(100.0, result))


def _complex_expression(tree: ast.Expression, z: complex) -> complex:
    def value(node: ast.expr) -> complex:
        if isinstance(node, ast.Constant):
            return complex(node.value)
        if isinstance(node, ast.Name):
            if node.id == "z":
                return z
            raise ValueError(f"Unsupported variable '{node.id}' in complex function.")
        if isinstance(node, ast.UnaryOp):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.Call):
            fn = _COMPLEX_FUNCTIONS[node.func.id]
            return complex(fn(value(node.args[0])))
        left, right = value(node.left), value(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        return left ** right

    result = value(tree.body)
    if not (math.isfinite(result.real) and math.isfinite(result.imag)) or abs(result) > 10**6:
        raise ValueError("Complex expression exceeds approximate preview's finite coordinate range.")
    return result


def _progress(start: float, duration: float, time: float, easing: str) -> float:
    if duration <= 0:
        return 1.0 if time >= start else 0.0
    alpha = max(0.0, min(1.0, float((Decimal(str(time)) - Decimal(str(start))) / Decimal(str(duration)))))
    if easing == "smooth":
        error = 1 / (1 + math.exp(5))
        return max(0.0, min(1.0, ((1 / (1 + math.exp(-10 * (alpha - 0.5)))) - error) / (1 - 2 * error)))
    if easing == "ease_in_sine":
        return 1 - math.cos(alpha * math.pi / 2)
    if easing == "ease_out_sine":
        return math.sin(alpha * math.pi / 2)
    if easing == "ease_in_out_sine":
        return (1 - math.cos(alpha * math.pi)) / 2
    return alpha


def _frame_placement(bounds: Bounds, width: float, height: float, visible: bool, opacity: float) -> FramePlacement:
    if not visible or opacity <= 0:
        return "hidden"
    left, bottom, right, top = bounds
    half_width, half_height = width / 2, height / 2
    if right < -half_width or left > half_width or top < -half_height or bottom > half_height:
        return "outside"
    if left < -half_width or right > half_width or bottom < -half_height or top > half_height:
        return "crossing"
    return "inside"


def _color(first: str, second: str, alpha: float) -> str:
    channels = [
        round(int(first[index : index + 2], 16) * (1 - alpha) + int(second[index : index + 2], 16) * alpha)
        for index in (1, 3, 5)
    ]
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def _circle_points(cx: float, cy: float, rx: float, ry: float, segments: int = 64, *, reverse: bool = False) -> list[Point]:
    direction = -1.0 if reverse else 1.0
    return [(cx + rx * math.cos(direction * i * 2 * math.pi / segments),
             cy + ry * math.sin(direction * i * 2 * math.pi / segments)) for i in range(segments)]


def _arc_points(radius: float, start_angle: float, angle: float, cx: float = 0.0, cy: float = 0.0) -> list[Point]:
    steps = max(16, min(128, int(math.ceil(abs(angle) * 24)) + 1))
    return [
        (cx + radius * math.cos(start_angle + angle * i / steps),
         cy + radius * math.sin(start_angle + angle * i / steps))
        for i in range(steps + 1)
    ]


def _box_path(left: float, bottom: float, right: float, top: float) -> list[Point]:
    return [(left, bottom), (right, bottom), (right, top), (left, top)]


def _arrow_paths(start: Point, end: Point, *, double: bool = False) -> list[list[Point]]:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        pts = _circle_points(start[0], start[1], 0.065, 0.065, segments=16)
        return [[*pts, pts[0]]]
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    tip = min(0.35, 0.25 * length)
    hw = tip * 0.5
    shaft_start = (start[0] + tip * ux, start[1] + tip * uy) if double else start
    shaft_end = (end[0] - tip * ux, end[1] - tip * uy)
    paths: list[list[Point]] = [[shaft_start, shaft_end]]
    end_base = (end[0] - tip * ux, end[1] - tip * uy)
    paths.append([
        end,
        (end_base[0] + hw * nx, end_base[1] + hw * ny),
        (end_base[0] - hw * nx, end_base[1] - hw * ny),
        end,
    ])
    if double:
        start_base = (start[0] + tip * ux, start[1] + tip * uy)
        paths.append([
            start,
            (start_base[0] + hw * nx, start_base[1] + hw * ny),
            (start_base[0] - hw * nx, start_base[1] - hw * ny),
            start,
        ])
    return paths


def _dashed_line_paths(start: Point, end: Point, dash_length: float) -> list[list[Point]]:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return [[start, end]]
    step = max(float(dash_length), length / 200.0, 1e-3)
    ux, uy = dx / length, dy / length
    paths: list[list[Point]] = []
    pos = 0.0
    while pos < length - 1e-9:
        end_pos = min(length, pos + step)
        paths.append([
            (start[0] + ux * pos, start[1] + uy * pos),
            (start[0] + ux * end_pos, start[1] + uy * end_pos),
        ])
        pos += 2.0 * step
    return paths or [[start, end]]


def _brace_paths(bounds: Bounds, direction: str) -> list[list[Point]]:
    left, bottom, right, top = bounds
    cx, cy = (left + right) / 2.0, (bottom + top) / 2.0
    offset = 0.14
    depth = 0.24
    if direction in {"down", "up"}:
        span = max(right - left, 0.2)
        sign = -1.0 if direction == "down" else 1.0
        base_y = (bottom if direction == "down" else top) + sign * offset
        mid_y = base_y + sign * (depth * 0.48)
        tip_y = base_y + sign * depth
        c = min(0.16, span * 0.12)
        return [[
            (left, base_y),
            (left + c, mid_y),
            (cx - c, mid_y),
            (cx, tip_y),
            (cx + c, mid_y),
            (right - c, mid_y),
            (right, base_y),
        ]]
    span = max(top - bottom, 0.2)
    sign = -1.0 if direction == "left" else 1.0
    base_x = (left if direction == "left" else right) + sign * offset
    mid_x = base_x + sign * (depth * 0.48)
    tip_x = base_x + sign * depth
    c = min(0.16, span * 0.12)
    return [[
        (base_x, bottom),
        (mid_x, bottom + c),
        (mid_x, cy - c),
        (tip_x, cy),
        (mid_x, cy + c),
        (mid_x, top - c),
        (base_x, top),
    ]]


def _text_dimensions(kind: str, p: dict[str, Any]) -> tuple[float, float]:
    scale = float(p.get("font_size", 48 if kind in {"formula", "math_terms"} else 36)) / 48.0
    if kind == "formula":
        tex = str(p.get("tex", ""))
        tall = 1.8 if any(token in tex for token in ("\\frac", "\\int", "\\sum")) else 1.0
        glyphs = len(re.sub(r"[{}^_\s]", "", re.sub(r"\\[a-zA-Z]+", "x", tex)))
        return 0.24 * scale * max(glyphs, 1), 0.55 * scale * tall
    if kind == "math_terms":
        terms = p.get("terms") if isinstance(p.get("terms"), list) else []
        return 0.26 * scale * max(sum(len(str(term)) for term in terms) + len(terms), 1), 0.55 * scale
    if kind == "text_title":
        return 0.30 * max(len(str(p.get("text", ""))), 1), 0.60
    label = str(p.get("text", p.get("label", "")))
    return 0.22 * scale * max(len(label), 1), 0.42 * scale


def _beside_bounds(anchor: Bounds, direction: str, buff: float, width: float, height: float) -> Bounds:
    left, bottom, right, top = anchor
    cx, cy = (left + right) / 2.0, (bottom + top) / 2.0
    if direction == "up":
        cy = top + buff + height / 2.0
    elif direction == "down":
        cy = bottom - buff - height / 2.0
    elif direction == "left":
        cx = left - buff - width / 2.0
    else:
        cx = right + buff + width / 2.0
    return cx - width / 2.0, cy - height / 2.0, cx + width / 2.0, cy + height / 2.0


def _matrix_paths(rows: int, cols: int, cx: float = 0.0, cy: float = 0.0, *, prefix_width: float = 0.0) -> list[list[Point]]:
    cell_w, cell_h = 0.85, 0.62
    mat_w = max(1, cols) * cell_w
    mat_h = max(1, rows) * cell_h
    total_w = mat_w + (prefix_width + 0.3 if prefix_width > 0 else 0.0)
    left = cx - total_w / 2.0
    paths: list[list[Point]] = []
    if prefix_width > 0:
        px0, px1 = left, left + prefix_width
        py0, py1 = cy - 0.24, cy + 0.24
        paths.append([(px0, py0), (px1, py0), (px1, py1), (px0, py1), (px0, py0)])
        left = px1 + 0.3
    right = left + mat_w
    bottom, top = cy - mat_h / 2.0, cy + mat_h / 2.0
    bracket = 0.16
    paths.append([(left + bracket, bottom), (left, bottom), (left, top), (left + bracket, top)])
    paths.append([(right - bracket, bottom), (right, bottom), (right, top), (right - bracket, top)])
    for r in range(rows):
        for c in range(cols):
            ex = left + (c + 0.5) * cell_w
            ey = top - (r + 0.5) * cell_h
            hw, hh = cell_w * 0.28, cell_h * 0.26
            paths.append([(ex - hw, ey - hh), (ex + hw, ey - hh), (ex + hw, ey + hh), (ex - hw, ey + hh), (ex - hw, ey - hh)])
    return paths


def _invert_matrix(entries: list[list[float]]) -> list[list[float]]:
    n = len(entries)
    if n == 0 or any(len(row) != n for row in entries):
        raise ValueError("Matrix must be square to invert.")
    aug = [[float(entries[r][c]) for c in range(n)] + [1.0 if r == c else 0.0 for c in range(n)] for r in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            raise ValueError("Matrix is singular and cannot be inverted.")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        scale = aug[col][col]
        aug[col] = [val / scale for val in aug[col]]
        for r in range(n):
            if r != col:
                factor = aug[r][col]
                aug[r] = [aug[r][k] - factor * aug[col][k] for k in range(2 * n)]
    return [row[n:] for row in aug]


def _polyline_segments(paths: list[list[Point]], closed: bool) -> list[list[Point]]:
    result: list[list[Point]] = []
    for path in paths:
        if len(path) < 2:
            continue
        if closed and path[0] != path[-1]:
            result.append([*path, path[0]])
        else:
            result.append(list(path))
    return result


def _trim_paths(paths: list[list[Point]], closed: bool, start_frac: float, end_frac: float) -> list[list[Point]]:
    if end_frac <= start_frac + 1e-9:
        return []
    if start_frac <= 1e-9 and end_frac >= 1.0 - 1e-9:
        return [[pt for pt in path] for path in paths]
    polylines = _polyline_segments(paths, closed)
    lengths: list[list[float]] = []
    total_length = 0.0
    for poly in polylines:
        seg_lens = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(poly, poly[1:], strict=False)]
        lengths.append(seg_lens)
        total_length += sum(seg_lens)
    if total_length <= 1e-12:
        return [[pt for pt in path] for path in paths]
    lo = max(0.0, min(1.0, start_frac)) * total_length
    hi = max(0.0, min(1.0, end_frac)) * total_length
    trimmed: list[list[Point]] = []
    cursor = 0.0
    for poly, seg_lens in zip(polylines, lengths, strict=True):
        sub_out: list[Point] = []
        for idx, seg_len in enumerate(seg_lens):
            seg_start = cursor
            seg_end = cursor + seg_len
            cursor = seg_end
            if seg_len <= 1e-12 or seg_end < lo or seg_start > hi:
                continue
            p0, p1 = poly[idx], poly[idx + 1]
            t0 = max(0.0, (lo - seg_start) / seg_len)
            t1 = min(1.0, (hi - seg_start) / seg_len)
            q0 = (p0[0] + (p1[0] - p0[0]) * t0, p0[1] + (p1[1] - p0[1]) * t0)
            q1 = (p0[0] + (p1[0] - p0[0]) * t1, p0[1] + (p1[1] - p0[1]) * t1)
            if not sub_out:
                sub_out.append(q0)
            elif math.hypot(q0[0] - sub_out[-1][0], q0[1] - sub_out[-1][1]) > 1e-7:
                trimmed.append(sub_out)
                sub_out = [q0]
            sub_out.append(q1)
        if len(sub_out) >= 2:
            trimmed.append(sub_out)
    return trimmed


def _resample_polyline(poly: list[Point], count: int) -> list[Point]:
    if len(poly) == 0:
        return [(0.0, 0.0)] * count
    if len(poly) == 1:
        return [poly[0]] * count
    cumulative = [0.0]
    for a, b in zip(poly, poly[1:], strict=False):
        cumulative.append(cumulative[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = cumulative[-1]
    if total <= 1e-12:
        return [poly[0]] * count
    out: list[Point] = []
    seg = 0
    for i in range(count):
        target = total * i / max(1, count - 1)
        while seg + 1 < len(cumulative) - 1 and cumulative[seg + 1] < target:
            seg += 1
        span = cumulative[seg + 1] - cumulative[seg]
        frac = 0.0 if span <= 1e-12 else (target - cumulative[seg]) / span
        p0, p1 = poly[seg], poly[seg + 1]
        out.append((p0[0] + (p1[0] - p0[0]) * frac, p0[1] + (p1[1] - p0[1]) * frac))
    return out


def _morph_paths(
    src_paths: list[list[Point]],
    src_closed: bool,
    dst_paths: list[list[Point]],
    dst_closed: bool,
    alpha: float,
) -> list[list[Point]]:
    src = _polyline_segments(src_paths, src_closed)
    dst = _polyline_segments(dst_paths, dst_closed)
    if not src or not dst:
        return [[pt for pt in path] for path in (dst_paths if alpha >= 0.5 else src_paths)]
    n = max(len(src), len(dst))
    src_padded = [src[min(i, len(src) - 1)] for i in range(n)]
    dst_padded = [dst[min(i, len(dst) - 1)] for i in range(n)]
    samples = 48 if n <= 4 else 24
    morphed: list[list[Point]] = []
    for s_poly, d_poly in zip(src_padded, dst_padded, strict=True):
        s_pts = _resample_polyline(s_poly, samples)
        d_pts = _resample_polyline(d_poly, samples)
        morphed.append([
            (sx + (dx - sx) * alpha, sy + (dy - sy) * alpha)
            for (sx, sy), (dx, dy) in zip(s_pts, d_pts, strict=True)
        ])
    return morphed


def _subdivide_paths(paths: list[list[Point]], closed: bool, max_step: float = 0.15) -> list[list[Point]]:
    out: list[list[Point]] = []
    total_pts = 0
    for poly in _polyline_segments(paths, closed):
        sub: list[Point] = [poly[0]]
        for a, b in zip(poly, poly[1:], strict=False):
            dist = math.hypot(b[0] - a[0], b[1] - a[1])
            steps = max(1, min(48, int(math.ceil(dist / max_step))))
            if total_pts + steps > 2400:
                steps = 1
            for k in range(1, steps + 1):
                frac = k / steps
                sub.append((a[0] + (b[0] - a[0]) * frac, a[1] + (b[1] - a[1]) * frac))
            total_pts += steps
        if closed and len(sub) > 1 and sub[0] == sub[-1]:
            sub.pop()
        out.append(sub)
    return out


def _point_and_tangent_at_proportion(paths: list[list[Point]], closed: bool, alpha: float) -> tuple[Point, Point]:
    polylines = _polyline_segments(paths, closed)
    segments: list[tuple[Point, Point, float]] = []
    total = 0.0
    for poly in polylines:
        for a, b in zip(poly, poly[1:], strict=False):
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if length > 1e-12:
                segments.append((a, b, length))
                total += length
    if not segments:
        return (0.0, 0.0), (1.0, 0.0)
    target = max(0.0, min(1.0, alpha)) * total
    cursor = 0.0
    for a, b, length in segments:
        if cursor + length >= target - 1e-12:
            frac = max(0.0, min(1.0, (target - cursor) / length))
            pt = (a[0] + (b[0] - a[0]) * frac, a[1] + (b[1] - a[1]) * frac)
            return pt, ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        cursor += length
    a, b, length = segments[-1]
    return b, ((b[0] - a[0]) / length, (b[1] - a[1]) / length)


def _topological_node_ids(ir: AnimationSceneIR) -> list[str]:
    by_id = {node.id: node for node in ir.nodes}
    incoming = {node_id: 0 for node_id in by_id}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in by_id}
    for edge in ir.connections:
        incoming[edge.target.node_id] += 1
        outgoing[edge.source.node_id].append(edge.target.node_id)
    ready = sorted(node_id for node_id, count in incoming.items() if count == 0)
    ordered: list[str] = []
    while ready:
        current = ready.pop(0)
        ordered.append(current)
        for nxt in sorted(outgoing[current]):
            incoming[nxt] -= 1
            if incoming[nxt] == 0:
                ready.append(nxt)
                ready.sort()
    return ordered


def _flatten_events(
    events: list[IREvent],
    nodes: dict[str, Any],
    kinds: dict[str, str],
    inputs_list: dict[tuple[str, str], list[str]],
) -> list[_ScheduledAction]:
    repeat_counts: dict[str, int] = {}
    for node_id, node in nodes.items():
        if kinds[node_id] == "control_repeat":
            for anim_id in inputs_list.get((node_id, "animation"), ()):
                repeat_counts[anim_id] = int(node.parameters["count"])

    flat: list[_ScheduledAction] = []

    def expand(node_id: str, start: float, duration: float, easing: str, repeats: int = 1) -> None:
        if repeats > 1:
            step = duration / repeats
            for idx in range(repeats):
                expand(node_id, start + idx * step, step, easing, repeats=1)
            return
        kind = kinds[node_id]
        if kind in ANIMATION_GROUP_KINDS:
            children = inputs_list.get((node_id, "steps"), [])
            if not children:
                return
            if kind == "animation_group":
                lag = 0.0
            elif kind == "animation_succession":
                lag = 1.0
            else:
                lag = max(0.0, float(nodes[node_id].parameters.get("lag_ratio", 0.4)))
            total = (len(children) - 1) * lag + 1.0
            child_dur = duration / total
            for idx, child_id in enumerate(children):
                child_start = start + duration * (idx * lag / total)
                expand(child_id, child_start, child_dur, easing, repeats=repeat_counts.get(child_id, 1))
            return
        flat.append(_ScheduledAction(node_id=node_id, kind=kind, start=start, duration=duration, easing=easing))

    for event in sorted(events, key=lambda item: (item.start, item.node_id)):
        expand(event.node_id, event.start, event.duration, event.easing, repeats=repeat_counts.get(event.node_id, 1))
    return sorted(flat, key=lambda item: (item.start, item.node_id))


@lru_cache(maxsize=256)
def _parsed_expression(source: str, variables: frozenset[str]) -> ast.Expression:
    # Private to this evaluator: we only read the returned AST, never rewrite or expose it.
    return _validate_expression(source, set(variables))


def parse_expression(source: str, variables: set[str]) -> ast.Expression:
    # Do not retain unbounded source text (e.g. long whitespace around a small valid AST).
    if len(source) > 1024:
        return _validate_expression(source, variables)
    return _parsed_expression(source, frozenset(variables))


_PACK_POINT = Struct("!dd")
_PACK_TIME = Struct("!d")


def _trace_base_key(shape: _Geometry) -> bytes:
    """Generic trace probes use base paths at the *outer* playhead; a group may contain a live object."""
    digest = hashlib.sha256()
    for path in shape.paths:
        digest.update(len(path).to_bytes(8, "big"))
        for x, y in path:
            digest.update(_PACK_POINT.pack(x, y))
    return digest.digest()


class _TraceHistory:
    """Exact sampled centers for one immutable IR; no resampling or rounding of the old 96-step grid."""

    CAPACITY = 2048

    def __init__(self) -> None:
        self._points: OrderedDict[tuple[str, bytes, bytes], Point] = OrderedDict()
        self._lock = Lock()
        self._time = -1.0
        self._generation = 0

    def begin_frame(self, time: float) -> int:
        with self._lock:
            if time < self._time:
                self._points.clear()
                self._generation += 1
            self._time = time
            return self._generation

    def centers(self, generation: int, source: str, base: bytes, times: list[float],
                sample: Callable[[str, float], Point]) -> list[Point]:
        keys = [(source, base, _PACK_TIME.pack(t)) for t in times]
        found = {}
        with self._lock:
            if generation == self._generation:
                for key in keys:
                    if key in self._points:
                        found[key] = self._points[key]
                        self._points.move_to_end(key)
        # Expensive work is outside the lock. Failed/partial calculations are never published.
        fresh = {key: sample(source, t) for key, t in zip(keys, times, strict=True) if key not in found}
        if fresh:
            with self._lock:
                # A concurrent seek may have reset the history since this frame began.
                if generation == self._generation:
                    self._points.update(fresh)
                    while len(self._points) > self.CAPACITY:
                        self._points.popitem(last=False)
            found.update(fresh)
        return [found[key] for key in keys]


class PreparedEvaluation:
    """Private copy of a successfully lowered scene and its bounded history, never caller-owned models."""

    def __init__(self, ir: AnimationSceneIR) -> None:
        self._ir = ir.model_copy(deep=True)
        canonical = self._ir.canonical_bytes()
        self.canonical_size = len(canonical)
        self._digest = hashlib.sha256(canonical).hexdigest()
        self._history = _TraceHistory()

    def at(self, time: float) -> EvaluatedScene:
        return _evaluate_scene(self._ir, time, self._history, self._digest)


def evaluate_scene(ir: AnimationSceneIR, time: float) -> EvaluatedScene:
    """Independent evaluation for callers without an immutable, prepared scene."""
    return _evaluate_scene(ir, time, None, None)


def _evaluate_scene(ir: AnimationSceneIR, time: float, history: _TraceHistory | None, digest: str | None) -> EvaluatedScene:
    nodes = {node.id: node for node in ir.nodes}
    kinds = {node.id: COMPONENT_BY_ID[node.component_id]["kind"] for node in ir.nodes}
    inputs_list: dict[tuple[str, str], list[str]] = {}
    for edge in sorted(ir.connections, key=lambda item: (item.target.node_id, item.target.handle, item.order)):
        inputs_list.setdefault((edge.target.node_id, edge.target.handle), []).append(edge.source.node_id)

    def first_input(node_id: str, handle: str) -> str | None:
        items = inputs_list.get((node_id, handle))
        return items[0] if items else None

    warnings: list[EvaluationWarning] = []
    warned_keys: set[tuple[str, str, str]] = set()

    def warn(node_id: str, operation: str, category: Literal["stateful", "unsupported"], message: str) -> None:
        key = (node_id, operation, message)
        if key not in warned_keys:
            warned_keys.add(key)
            warnings.append(EvaluationWarning(nodeId=node_id, operation=operation, category=category, message=message))

    config = ir.config.model_dump()
    for node in ir.nodes:
        kind, p = kinds[node.id], node.parameters
        if node.behavior == "scene":
            fields = {
                "scene_configure_camera": ("frame_width", "frame_height"),
                "scene_set_background": ("background",),
                "scene_set_frame_rate": ("frame_rate",),
                "scene_configure_resolution": ("pixel_width", "pixel_height"),
            }.get(kind, ())
            config.update({field_name: p[field_name] for field_name in fields})
        elif node.behavior == "animation" and kind not in _ACTIONS:
            stateful = kind.startswith("camera_") or "trace" in kind
            warn(
                node.id,
                kind,
                "stateful" if stateful else "unsupported",
                f"{COMPONENT_BY_ID[node.component_id]['name']} needs a Manim frame.",
            )
        elif node.behavior == "object" and kind not in _SHAPES | _DATA_VALUE_KINDS | PATH_KINDS:
            warn(
                node.id,
                kind,
                "stateful" if kind.startswith("binding_") else "unsupported",
                f"{COMPONENT_BY_ID[node.component_id]['name']} needs a Manim frame.",
            )

    duration = float(max((event_end(event) for event in ir.events), default=Decimal(".2")))
    time = min(time, duration)
    generation = history.begin_frame(time) if history is not None else 0
    pixel_width, pixel_height = preset_pixel_dimensions(config["quality"])
    if config["pixel_width"] is not None and config["pixel_height"] is not None:
        pixel_width, pixel_height = config["pixel_width"], config["pixel_height"]
    frame_width = config["frame_width"]
    # Cairo derives its scene height from the raster aspect ratio and frame width.
    frame_height = frame_width / (pixel_width / pixel_height)

    ordered_ids = _topological_node_ids(ir)
    flat_actions = _flatten_events(list(ir.events), nodes, kinds, inputs_list)
    frozen_objects: set[str] = set()

    # Check stateful constraints on live objects and moving axes/paths without blanking unrelated objects.
    live_axes_users: dict[str, set[str]] = {}
    for node in ir.nodes:
        if kinds[node.id] in _LIVE_AXES_DEPENDENTS:
            axes_id = first_input(node.id, "axes")
            if axes_id:
                live_axes_users.setdefault(axes_id, set()).add(node.id)

    tracker_anim_events = [action for action in flat_actions if action.kind == "animate_tracker"]

    def tracker_roots(node_id: str) -> set[str]:
        roots: set[str] = set()
        stack = [node_id]
        seen: set[str] = set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            if kinds.get(cur) == "scalar_tracker":
                roots.add(cur)
            elif kinds.get(cur) == "binding_tracker_expression":
                for handle in ("left", "right"):
                    parent = first_input(cur, handle)
                    if parent:
                        stack.append(parent)
        return roots

    for action in flat_actions:
        target = first_input(action.node_id, "object")
        if action.kind not in _ACTIONS:
            if target:
                frozen_objects.add(target)
            continue
        if target in live_axes_users and action.kind in {"shift", "move_to", "scale", "rotate", "apply_matrix"}:
            warn(action.node_id, action.kind, "stateful", "Moving axes with live points need a Manim frame.")
            frozen_objects.update(live_axes_users[target])
        if action.kind == "move_along_path":
            path_id = first_input(action.node_id, "path")
            if path_id is None or kinds.get(path_id) not in PATH_KINDS:
                warn(action.node_id, action.kind, "unsupported", "This path needs a Manim frame.")
                if target:
                    frozen_objects.add(target)
        if target and kinds.get(target) == "point_on_graph":
            tracker_id = first_input(target, "tracker")
            roots = tracker_roots(tracker_id) if tracker_id else set()
            changing = [item for item in tracker_anim_events if first_input(item.node_id, "tracker") in roots]
            if any(
                Decimal(str(item.start)) < Decimal(str(action.start)) + Decimal(str(action.duration))
                and Decimal(str(action.start)) < Decimal(str(item.start)) + Decimal(str(item.duration))
                for item in changing
            ):
                warn(action.node_id, action.kind, "stateful", "A live point animated with its tracker needs a Manim frame.")
                frozen_objects.add(target)

    def tracker_values_at(sample_time: float) -> dict[str, float]:
        values = {node.id: float(node.parameters["value"]) for node in ir.nodes if kinds[node.id] == "scalar_tracker"}
        for action in tracker_anim_events:
            if action.start <= sample_time:
                source = first_input(action.node_id, "tracker")
                if source and source in values:
                    target_val = float(nodes[action.node_id].parameters["target_value"])
                    alpha = _progress(action.start, action.duration, sample_time, action.easing)
                    values[source] += (target_val - values[source]) * alpha
        for node_id in ordered_ids:
            if kinds[node_id] == "binding_tracker_expression":
                left_id = first_input(node_id, "left")
                right_id = first_input(node_id, "right")
                if left_id not in values:
                    continue
                left_val = values[left_id]
                right_val = values.get(right_id, 0.0) if right_id else 0.0
                tree = parse_expression(nodes[node_id].parameters["expression"], {"a", "b"})
                values[node_id] = _bounded_expression(tree, {"a": left_val, "b": right_val})
        return values

    trackers = tracker_values_at(time)

    # Evaluate data-only vector / matrix values in topological order.
    vector_values: dict[str, Point] = {}
    matrix_values: dict[str, list[list[float]]] = {}
    scalar_values: dict[str, float] = {}
    for node_id in ordered_ids:
        kind, p = kinds[node_id], nodes[node_id].parameters
        if kind in {"position_value", "velocity_value", "acceleration_value", "force_vector"}:
            vector_values[node_id] = (float(p["x"]), float(p["y"]))
        elif kind == "gravity_vector":
            vector_values[node_id] = (0.0, -float(p["g"]))
        elif kind == "mass_value":
            scalar_values[node_id] = float(p["mass"])
        elif kind == "force_to_acceleration":
            force_id = first_input(node_id, "force")
            mass_id = first_input(node_id, "mass")
            if force_id in vector_values and mass_id in scalar_values and abs(scalar_values[mass_id]) > 1e-12:
                fx, fy = vector_values[force_id]
                mass = scalar_values[mass_id]
                vector_values[node_id] = (fx / mass, fy / mass)
        elif kind == "algebra_vector_value":
            coords = p["coordinates"]
            vector_values[node_id] = (float(coords[0]), float(coords[1]))
        elif kind == "algebra_matrix_value":
            matrix_values[node_id] = [[float(v) for v in row] for row in p["entries"]]
        elif kind == "mechanics_net_force":
            forces = [vector_values[fid] for fid in inputs_list.get((node_id, "forces"), ()) if fid in vector_values]
            vector_values[node_id] = (sum(f[0] for f in forces), sum(f[1] for f in forces))

    def coordinates(axes_id: str | None, x: float, y: float) -> Point:
        if axes_id is None:
            return x, y
        p = nodes[axes_id].parameters
        sx = float(p["x_length"]) / (float(p["x_max"]) - float(p["x_min"]))
        sy = float(p["y_length"]) / (float(p["y_max"]) - float(p["y_min"]))
        return (x - (float(p["x_max"]) + float(p["x_min"])) / 2.0) * sx, (
            y - (float(p["y_max"]) + float(p["y_min"])) / 2.0
        ) * sy

    def default_axes_coordinates(x: float, y: float, x_min: float, x_max: float) -> Point:
        sx = 12.0 / max(x_max - x_min, 1e-6)
        sy = 6.0 / 12.0
        return (x - (x_max + x_min) / 2.0) * sx, (y - 2.0) * sy

    primary_actions: dict[str, list[_ScheduledAction]] = {}
    transform_targets: dict[str, list[_ScheduledAction]] = {}
    for action in flat_actions:
        target = first_input(action.node_id, "object")
        if target:
            primary_actions.setdefault(target, []).append(action)
        if action.kind in _TRANSFORMS:
            dst = first_input(action.node_id, "target")
            if dst:
                transform_targets.setdefault(dst, []).append(action)

    for node_id, kind in kinds.items():
        if kind in PATH_KINDS:
            moving = [
                action
                for action in flat_actions
                if action.kind == "move_along_path" and first_input(action.node_id, "path") == node_id
            ]
            changing = primary_actions.get(node_id, [])
            if moving and any(action.kind in {"shift", "move_to", "rotate", "scale", "apply_matrix"} for action in changing):
                warn(node_id, kind, "stateful", "Transformed motion paths need a Manim frame.")
                for action in moving:
                    target = first_input(action.node_id, "object")
                    if target:
                        frozen_objects.add(target)

    geometry: dict[str, _Geometry] = {}
    deferred_traces: list[str] = []

    for node_id in ordered_ids:
        kind, p = kinds[node_id], nodes[node_id].parameters
        if kind not in _SHAPES | PATH_KINDS:
            continue
        if kind == "binding_trace_path":
            deferred_traces.append(node_id)
            continue
        try:
            closed = True
            fill = 0.0
            stroke = 1.0
            color = str(p.get("color", "#58a6ff"))
            fidelity: ObjectFidelity = "approximate" if kind in _APPROXIMATE_SHAPES else "exact"
            term_boxes: list[Bounds] | None = None
            metadata: dict[str, Any] = {}

            if kind in PATH_KINDS:
                model = analytic_path(ir, node_id)
                closed = False
                paths = [[model.position(model.duration * i / 128) for i in range(129)]]
            elif kind in {"circle", "dot", "ellipse", "point_on_graph"}:
                cx, cy = (float(p["x"]), float(p["y"])) if kind == "dot" else (0.0, 0.0)
                if kind == "point_on_graph":
                    tracker_id = first_input(node_id, "tracker")
                    axes_id = first_input(node_id, "axes")
                    if tracker_id not in trackers or axes_id not in nodes:
                        raise ValueError("Point on Graph requires connected axes and tracker.")
                    x_val = trackers[tracker_id]
                    y_val = _expression(parse_expression(p["expression"], {"x"}), {"x": x_val})
                    cx, cy = coordinates(axes_id, x_val, y_val)
                rx, ry = (float(p["width"]) / 2.0, float(p["height"]) / 2.0) if kind == "ellipse" else (float(p["radius"]), float(p["radius"]))
                paths = [_circle_points(cx, cy, rx, ry, segments=64)]
                fill = 1.0 if kind in {"dot", "point_on_graph"} else 0.0
            elif kind == "binding_parametric_point":
                tracker_id = first_input(node_id, "tracker")
                axes_id = first_input(node_id, "axes")
                if tracker_id not in trackers:
                    raise ValueError("Parametric Point requires a connected tracker.")
                t_val = trackers[tracker_id]
                x_val = _bounded_expression(parse_expression(p["x_expression"], {"t"}), {"t": t_val})
                y_val = _bounded_expression(parse_expression(p["y_expression"], {"t"}), {"t": t_val})
                cx, cy = coordinates(axes_id, x_val, y_val) if axes_id in nodes else (x_val, y_val)
                r = float(p["radius"])
                paths = [_circle_points(cx, cy, r, r, segments=64)]
                fill = 1.0
            elif kind in {"square", "rectangle"}:
                w, h = (float(p["side"]), float(p["side"])) if kind == "square" else (float(p["width"]), float(p["height"]))
                paths = [_box_path(-w / 2.0, -h / 2.0, w / 2.0, h / 2.0)]
            elif kind == "triangle":
                s = float(p["size"]) / 2.0
                paths = [[(0.0, s), (-s * math.sqrt(3.0) / 2.0, -s / 2.0), (s * math.sqrt(3.0) / 2.0, -s / 2.0)]]
            elif kind == "regular_polygon":
                sides = int(p["sides"])
                r = float(p["radius"])
                start_angle = math.pi / 2.0 if sides % 2 == 1 else 0.0
                paths = [[(r * math.cos(start_angle + 2 * math.pi * i / sides),
                           r * math.sin(start_angle + 2 * math.pi * i / sides)) for i in range(sides)]]
            elif kind == "star":
                pts_n = int(p["points"])
                r_out, r_in = float(p["outer_radius"]), float(p["inner_radius"])
                verts: list[Point] = []
                for i in range(2 * pts_n):
                    angle = math.pi / 2.0 + math.pi * i / pts_n
                    r = r_out if i % 2 == 0 else r_in
                    verts.append((r * math.cos(angle), r * math.sin(angle)))
                paths = [verts]
            elif kind == "polygon":
                paths = [[(float(pt[0]), float(pt[1])) for pt in p["vertices"]]]
            elif kind == "line":
                closed = False
                paths = [[(float(p["start"][0]), float(p["start"][1])), (float(p["end"][0]), float(p["end"][1]))]]
            elif kind == "dashed_line":
                closed = False
                paths = _dashed_line_paths(
                    (float(p["start"][0]), float(p["start"][1])),
                    (float(p["end"][0]), float(p["end"][1])),
                    float(p["dash_length"]),
                )
            elif kind in {"arrow", "double_arrow"}:
                closed = False
                paths = _arrow_paths(
                    (float(p["start"][0]), float(p["start"][1])),
                    (float(p["end"][0]), float(p["end"][1])),
                    double=(kind == "double_arrow"),
                )
            elif kind == "vector":
                closed = False
                paths = _arrow_paths((0.0, 0.0), (float(p["x"]), float(p["y"])))
            elif kind == "arc":
                closed = False
                paths = [_arc_points(float(p["radius"]), float(p["start_angle"]), float(p["angle"]))]
            elif kind == "sector":
                fill = float(p["fill_opacity"])
                arc_pts = _arc_points(float(p["radius"]), float(p["start_angle"]), float(p["angle"]))
                paths = [[(0.0, 0.0), *arc_pts]]
            elif kind == "annulus":
                r_in, r_out = float(p["inner_radius"]), float(p["outer_radius"])
                if r_in >= r_out:
                    raise ValueError("Annulus inner radius must be smaller than outer radius.")
                fill = float(p["fill_opacity"])
                paths = [_circle_points(0.0, 0.0, r_out, r_out, 64), _circle_points(0.0, 0.0, r_in, r_in, 64, reverse=True)]
            elif kind == "annular_sector":
                r_in, r_out = float(p["inner_radius"]), float(p["outer_radius"])
                if r_in >= r_out:
                    raise ValueError("Annular sector inner radius must be smaller than outer radius.")
                fill = float(p["fill_opacity"])
                outer = _arc_points(r_out, float(p["start_angle"]), float(p["angle"]))
                inner = list(reversed(_arc_points(r_in, float(p["start_angle"]), float(p["angle"]))))
                paths = [[*outer, *inner]]
            elif kind == "axes":
                closed = False
                paths = [
                    [coordinates(node_id, float(p["x_min"]), 0.0), coordinates(node_id, float(p["x_max"]), 0.0)],
                    [coordinates(node_id, 0.0, float(p["y_min"])), coordinates(node_id, 0.0, float(p["y_max"]))],
                ]
            elif kind == "number_plane":
                closed = False
                stroke = 0.75
                x_min, x_max = float(p["x_min"]), float(p["x_max"])
                y_min, y_max = float(p["y_min"]), float(p["y_max"])
                x_step = max(1, int(math.ceil((x_max - x_min) / 40.0)))
                y_step = max(1, int(math.ceil((y_max - y_min) / 40.0)))
                paths = []
                for ix in range(math.ceil(x_min), math.floor(x_max) + 1, x_step):
                    paths.append([coordinates(node_id, float(ix), y_min), coordinates(node_id, float(ix), y_max)])
                for iy in range(math.ceil(y_min), math.floor(y_max) + 1, y_step):
                    paths.append([coordinates(node_id, x_min, float(iy)), coordinates(node_id, x_max, float(iy))])
                if not paths:
                    paths = [
                        [coordinates(node_id, x_min, 0.0), coordinates(node_id, x_max, 0.0)],
                        [coordinates(node_id, 0.0, y_min), coordinates(node_id, 0.0, y_max)],
                    ]
            elif kind == "function_graph":
                axes_id = first_input(node_id, "axes")
                tree = parse_expression(p["expression"], {"x"})
                x_min, x_max = float(p["x_min"]), float(p["x_max"])
                gaps = sorted({float(at) for at in p.get("discontinuities", []) if x_min <= float(at) <= x_max})
                intervals: list[tuple[float, float]] = []
                if gaps:
                    bounds_pts = sorted({x_min, x_max, *gaps})
                    dt = min(0.001, min(b - a for a, b in zip(bounds_pts, bounds_pts[1:], strict=False)) / 4.0)
                    for a, b in zip(bounds_pts, bounds_pts[1:], strict=False):
                        lo_x = a + dt if a in gaps else a
                        hi_x = b - dt if b in gaps else b
                        if hi_x > lo_x:
                            intervals.append((lo_x, hi_x))
                else:
                    intervals.append((x_min, x_max))
                closed = False
                paths = []
                for lo_x, hi_x in intervals:
                    samples = max(16, int(round(128 * (hi_x - lo_x) / max(x_max - x_min, 1e-6))))
                    sub: list[Point] = []
                    for i in range(samples + 1):
                        x_val = lo_x + (hi_x - lo_x) * i / samples
                        y_val = _expression(tree, {"x": x_val})
                        pt = coordinates(axes_id, x_val, y_val) if axes_id in nodes else default_axes_coordinates(x_val, y_val, x_min, x_max)
                        sub.append(pt)
                    paths.append(sub)
            elif kind == "tangent_line":
                graph_id = first_input(node_id, "graph")
                if graph_id not in geometry:
                    raise ValueError("Tangent Line requires a supported graph input.")
                g = geometry[graph_id]
                pt, unit = _point_and_tangent_at_proportion(g.paths, g.closed, float(p["alpha"]))
                half = float(p["length"]) / 2.0
                closed = False
                paths = [[(pt[0] - half * unit[0], pt[1] - half * unit[1]), (pt[0] + half * unit[0], pt[1] + half * unit[1])]]
            elif kind == "plot_tangent_at_x":
                graph_id = first_input(node_id, "graph")
                axes_id = first_input(node_id, "axes")
                if graph_id not in nodes or axes_id not in nodes:
                    raise ValueError("Tangent at X requires connected graph and axes.")
                tree = parse_expression(nodes[graph_id].parameters["expression"], {"x"})
                x0 = float(p["at_x"])
                hw = float(p["half_width"])
                y0 = _expression(tree, {"x": x0})
                slope = (_expression(tree, {"x": x0 + 1e-5}) - _expression(tree, {"x": x0 - 1e-5})) / 2e-5
                closed = False
                paths = [[coordinates(axes_id, x0 - hw, y0 - slope * hw), coordinates(axes_id, x0 + hw, y0 + slope * hw)]]
            elif kind == "reactive_secant":
                axes_id = first_input(node_id, "axes")
                tracker_id = first_input(node_id, "tracker")
                if axes_id not in nodes or tracker_id not in trackers:
                    raise ValueError("Secant Line requires connected axes and tracker.")
                tree = parse_expression(p["expression"], {"x"})
                x0 = trackers[tracker_id]
                x1 = x0 + float(p["delta"])
                y0 = _expression(tree, {"x": x0})
                y1 = _expression(tree, {"x": x1})
                closed = False
                paths = [[coordinates(axes_id, x0, y0), coordinates(axes_id, x1, y1)]]
            elif kind == "plot_riemann_rectangles":
                axes_id = first_input(node_id, "axes")
                if axes_id not in nodes:
                    raise ValueError("Riemann Rectangles requires connected axes.")
                tree = parse_expression(p["expression"], {"x"})
                left_x, right_x, dx = float(p["left"]), float(p["right"]), float(p["dx"])
                sample_mode = str(p.get("sample", "left"))
                fill = 0.6
                paths = []
                cur = left_x
                guard = 0
                while cur < right_x - 1e-9 and guard < 200:
                    nxt = min(right_x, cur + dx)
                    sx = cur if sample_mode == "left" else (nxt if sample_mode == "right" else (cur + nxt) / 2.0)
                    y_val = _expression(tree, {"x": sx})
                    paths.append([
                        coordinates(axes_id, cur, 0.0),
                        coordinates(axes_id, nxt, 0.0),
                        coordinates(axes_id, nxt, y_val),
                        coordinates(axes_id, cur, y_val),
                    ])
                    cur = nxt
                    guard += 1
            elif kind == "binding_riemann_rectangles":
                axes_id = first_input(node_id, "axes")
                tracker_id = first_input(node_id, "tracker")
                if axes_id not in nodes or tracker_id not in trackers:
                    raise ValueError("Reactive Riemann Rectangles requires connected axes and tracker.")
                tree = parse_expression(p["expression"], {"x"})
                low, high = float(p["x_min"]), float(p["x_max"])
                count = max(1, min(40, int(round(trackers[tracker_id]))))
                dx = (high - low) / count
                fill = float(p["opacity"])
                paths = []
                for idx in range(count):
                    x0 = low + idx * dx
                    x1 = low + (idx + 1) * dx
                    y_val = _bounded_expression(tree, {"x": x0})
                    paths.append([
                        coordinates(axes_id, x0, 0.0),
                        coordinates(axes_id, x1, 0.0),
                        coordinates(axes_id, x1, y_val),
                        coordinates(axes_id, x0, y_val),
                    ])
            elif kind == "binding_area_under_curve":
                axes_id = first_input(node_id, "axes")
                tracker_id = first_input(node_id, "tracker")
                if axes_id not in nodes or tracker_id not in trackers:
                    raise ValueError("Reactive Area Under Curve requires connected axes and tracker.")
                tree = parse_expression(p["expression"], {"x"})
                low, high = float(p["x_min"]), float(p["x_max"])
                min_bound = low + min(0.001, (high - low) / 2.0)
                bound = max(min_bound, min(high, trackers[tracker_id]))
                curve_pts = [
                    coordinates(axes_id, x_val, _bounded_expression(tree, {"x": x_val}))
                    for x_val in (low + (bound - low) * i / 64 for i in range(65))
                ]
                fill = float(p["opacity"])
                paths = [[coordinates(axes_id, low, 0.0), *curve_pts, coordinates(axes_id, bound, 0.0)]]
            elif kind == "brace":
                target_id = first_input(node_id, "object")
                if target_id not in geometry:
                    raise ValueError("Brace requires a supported object.")
                closed = False
                color = "#ffffff"
                paths = _brace_paths(geometry[target_id].bounds(), str(p.get("direction", "down")))
            elif kind == "surrounding_rectangle":
                target_id = first_input(node_id, "object")
                if target_id not in geometry:
                    raise ValueError("Surrounding Rectangle requires a supported object.")
                b = float(p["buff"])
                left, bottom, right, top = geometry[target_id].bounds()
                paths = [_box_path(left - b, bottom - b, right + b, top + b)]
            elif kind == "group":
                child_ids = [cid for cid in inputs_list.get((node_id, "objects"), ()) if cid in geometry]
                if not child_ids:
                    raise ValueError("Group has no evaluable child objects.")
                children = [geometry[cid] for cid in child_ids]
                all_closed = all(child.closed for child in children)
                closed = all_closed
                paths = []
                for child in children:
                    if child.closed and not all_closed:
                        for path in child.paths:
                            paths.append([*path, path[0]] if path and path[0] != path[-1] else list(path))
                    else:
                        paths.extend([list(path) for path in child.paths])
                color = children[0].color
                fill = children[0].fill if all_closed else 0.0
                if any(child.fidelity == "approximate" for child in children):
                    fidelity = "approximate"
            elif kind == "basis_scene":
                closed = False
                stroke = 0.85
                color = "#58a6ff"
                paths = []
                for ix in range(-4, 5):
                    paths.append([(float(ix), -3.0), (float(ix), 3.0)])
                for iy in range(-3, 4):
                    paths.append([(-4.0, float(iy)), (4.0, float(iy))])
                paths.extend(_arrow_paths((0.0, 0.0), (1.0, 0.0)))
                paths.extend(_arrow_paths((0.0, 0.0), (0.0, 1.0)))
            elif kind == "algebra_project_vector":
                vec_id = first_input(node_id, "vector")
                dir_id = first_input(node_id, "direction")
                if vec_id not in vector_values or dir_id not in vector_values:
                    raise ValueError("Vector projection requires two vector values.")
                ux, uy = vector_values[vec_id]
                dx, dy = vector_values[dir_id]
                denom = dx * dx + dy * dy
                if denom < 1e-12:
                    raise ValueError("Projection direction vector cannot be zero.")
                coeff = (ux * dx + uy * dy) / denom
                proj = (coeff * dx, coeff * dy)
                closed = False
                paths = [*_arrow_paths((0.0, 0.0), (ux, uy)), *_arrow_paths((0.0, 0.0), (dx, dy)), *_arrow_paths((0.0, 0.0), proj)]
                if p.get("show_perpendicular", True) and math.hypot(ux - proj[0], uy - proj[1]) > 1e-6:
                    paths.extend(_dashed_line_paths((ux, uy), proj, 0.12))
            elif kind == "statistics_histogram":
                axes_id = first_input(node_id, "axes")
                if axes_id not in nodes:
                    raise ValueError("Histogram requires connected axes.")
                low, high, bins = float(p["minimum"]), float(p["maximum"]), int(p["bins"])
                edges = [low + (high - low) * index / bins for index in range(bins)] + [high]
                counts = [0] * bins
                for val in p["samples"]:
                    idx = max(0, min(bins - 1, bisect_right(edges, float(val)) - 1))
                    counts[idx] += 1
                fill = 0.78
                paths = [
                    [
                        coordinates(axes_id, edges[i], 0.0),
                        coordinates(axes_id, edges[i + 1], 0.0),
                        coordinates(axes_id, edges[i + 1], float(count)),
                        coordinates(axes_id, edges[i], float(count)),
                    ]
                    for i, count in enumerate(counts)
                    if count > 0
                ]
                if not paths:
                    paths = [_box_path(*coordinates(axes_id, low, 0.0), *coordinates(axes_id, high, 0.01))]
            elif kind in {"text", "formula", "text_title"}:
                w, h = _text_dimensions(kind, p)
                cx, cy = (0.0, 3.4) if kind == "text_title" else (float(p.get("x", 0.0)), float(p.get("y", 0.0)))
                fill = 0.08
                paths = [_box_path(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)]
            elif kind == "math_terms":
                w, h = _text_dimensions(kind, p)
                cx, cy = float(p.get("x", 0.0)), float(p.get("y", 0.0))
                terms = [str(term) for term in p.get("terms", [])] or ["x"]
                weights = [max(len(term), 1) + 0.5 for term in terms]
                total_weight = sum(weights)
                left_edge = cx - w / 2.0
                term_boxes = []
                paths = []
                cursor_x = left_edge
                for weight in weights:
                    tw = w * (weight / total_weight)
                    pad = min(0.04, tw * 0.08)
                    tb = (cursor_x + pad, cy - h / 2.0, cursor_x + tw - pad, cy + h / 2.0)
                    term_boxes.append(tb)
                    paths.append(_box_path(*tb))
                    cursor_x += tw
                fill = 0.08
            elif kind == "text_highlight_term":
                eq_id = first_input(node_id, "equation")
                if eq_id not in geometry:
                    raise ValueError("Highlight Term requires a supported equation.")
                eq_geom = geometry[eq_id]
                idx = int(p["term_index"])
                if eq_geom.term_boxes and 0 <= idx < len(eq_geom.term_boxes):
                    left, bottom, right, top = eq_geom.term_boxes[idx]
                else:
                    left, bottom, right, top = eq_geom.bounds()
                buff = 0.08
                fill = float(p["opacity"])
                paths = [_box_path(left - buff, bottom - buff, right + buff, top + buff)]
            elif kind == "text_decimal_number":
                val = float(p["value"])
                dp = int(p["decimal_places"])
                formatted = f"{val:+.{dp}f}" if p.get("include_sign") else f"{val:.{dp}f}"
                w, h = 0.24 * max(len(formatted), 1), 0.52
                fill = 0.08
                paths = [_box_path(-w / 2.0, -h / 2.0, w / 2.0, h / 2.0)]
            elif kind == "binding_decimal_readout":
                tracker_id = first_input(node_id, "tracker")
                if tracker_id not in trackers:
                    raise ValueError("Decimal Readout requires a connected tracker.")
                val = trackers[tracker_id]
                dp = int(p["precision"])
                scale = float(p.get("font_size", 26)) / 48.0
                formatted = f"{val:.{dp}f}"
                w, h = 0.24 * scale * max(len(formatted), 1), 0.52 * scale
                cx, cy = float(p["position"][0]), float(p["position"][1])
                fill = 0.08
                paths = [_box_path(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)]
            elif kind == "text_point_label":
                point_id = first_input(node_id, "point")
                if point_id not in geometry:
                    raise ValueError("Point Label requires a supported target.")
                label = str(p.get("label", ""))
                w, h = 0.30 * max(len(label), 1), 0.60
                box = _beside_bounds(geometry[point_id].bounds(), str(p.get("direction", "up")), float(p.get("buff", 0.15)), w, h)
                fill = 0.08
                paths = [_box_path(*box)]
            elif kind == "text_coordinate_label":
                axes_id = first_input(node_id, "axes")
                if axes_id not in nodes:
                    raise ValueError("Coordinate Label requires connected axes.")
                px, py = coordinates(axes_id, float(p["x"]), float(p["y"]))
                label = str(p.get("label", ""))
                w, h = 0.30 * max(len(label), 1), 0.60
                box = _beside_bounds((px - 0.08, py - 0.08, px + 0.08, py + 0.08), str(p.get("direction", "up")), 0.12, w, h)
                closed = False
                dot_loop = _circle_points(px, py, 0.08, 0.08, 16)
                rect = _box_path(*box)
                paths = [[*dot_loop, dot_loop[0]], [*rect, rect[0]]]
            elif kind == "matrix":
                entries = p["entries"]
                rows, cols = len(entries), len(entries[0]) if entries else 0
                closed = False
                paths = _matrix_paths(rows, cols)
            elif kind == "algebra_matrix_inverse":
                mat_id = first_input(node_id, "matrix")
                if mat_id not in matrix_values:
                    raise ValueError("Matrix Inverse requires a connected matrix value.")
                inv = _invert_matrix(matrix_values[mat_id])
                closed = False
                paths = _matrix_paths(len(inv), len(inv[0]), prefix_width=1.1)
            elif kind == "mechanics_force_diagram":
                force_ids = [fid for fid in inputs_list.get((node_id, "forces"), ()) if fid in vector_values]
                ox, oy = float(p["origin"][0]), float(p["origin"][1])
                scale = float(p["scale"])
                closed = False
                color = "#58a6ff"
                body = _box_path(ox - 0.4, oy - 0.31, ox + 0.4, oy + 0.31)
                paths = [[*body, body[0]]]
                for fid in force_ids:
                    fx, fy = vector_values[fid]
                    paths.extend(_arrow_paths((ox, oy), (ox + scale * fx, oy + scale * fy)))
            elif kind == "mechanics_quantity_arrow":
                ox, oy = float(p["origin"][0]), float(p["origin"][1])
                scale = float(p["scale"])
                vec: Point | None = None
                for handle in ("force", "velocity", "acceleration", "momentum", "impulse"):
                    src = first_input(node_id, handle)
                    if src and src in vector_values:
                        vec = vector_values[src]
                        break
                if vec is None:
                    raise ValueError("Quantity Arrow requires a connected vector quantity.")
                closed = False
                paths = _arrow_paths((ox, oy), (ox + scale * vec[0], oy + scale * vec[1]))
            elif kind == "network_graph":
                n_vertices = int(p["vertex_count"])
                size = float(p["size"])
                positions: dict[int, Point] = {}
                for idx in range(n_vertices):
                    angle = 2.0 * math.pi * idx / max(1, n_vertices)
                    positions[idx + 1] = (size * math.cos(angle), size * math.sin(angle))
                closed = False
                color = str(p.get("vertex_color", "#e1e8f1"))
                paths = []
                for u, v in p.get("edges", []):
                    if int(u) in positions and int(v) in positions:
                        paths.append([positions[int(u)], positions[int(v)]])
                for vx, vy in positions.values():
                    ring = _circle_points(vx, vy, 0.22, 0.22, 20)
                    paths.append([*ring, ring[0]])
                metadata["vertices"] = positions
                metadata["edges"] = [(int(u), int(v)) for u, v in p.get("edges", [])]
            elif kind == "network_breadth_first":
                graph_id = first_input(node_id, "graph")
                if graph_id not in geometry or "vertices" not in geometry[graph_id].metadata:
                    raise ValueError("Breadth-first traversal requires a connected network graph.")
                positions = geometry[graph_id].metadata["vertices"]
                adj: dict[int, list[int]] = {v: [] for v in positions}
                for u, v in geometry[graph_id].metadata.get("edges", []):
                    if u in adj and v in adj:
                        adj[u].append(v)
                        adj[v].append(u)
                for neighbors in adj.values():
                    neighbors.sort()
                start_v = int(p["start_vertex"])
                visited: list[int] = []
                seen_v: set[int] = set()
                if start_v in adj:
                    queue = deque([start_v])
                    seen_v.add(start_v)
                    while queue:
                        cur_v = queue.popleft()
                        visited.append(cur_v)
                        for nxt_v in adj[cur_v]:
                            if nxt_v not in seen_v:
                                seen_v.add(nxt_v)
                                queue.append(nxt_v)
                closed = False
                paths = []
                for v in visited:
                    vx, vy = positions[v]
                    box = _box_path(vx - 0.16, vy + 0.26, vx + 0.16, vy + 0.56)
                    paths.append([*box, box[0]])
                if not paths:
                    raise ValueError("Breadth-first traversal visited no vertices.")
            else:
                raise ValueError(f"{COMPONENT_BY_ID[nodes[node_id].component_id]['name']} needs a Manim frame.")

            geometry[node_id] = _Geometry(
                paths=paths,
                closed=closed,
                fill=fill,
                stroke=stroke,
                color=color,
                fidelity=fidelity,
                term_boxes=term_boxes,
                metadata=metadata,
            )
        except (ValueError, ArithmeticError, KeyError) as error:
            warn(node_id, kind, "unsupported", str(error))

    def sample_object_center(target_id: str, sample_time: float) -> Point:
        t_kind = kinds[target_id]
        t_p = nodes[target_id].parameters
        if t_kind == "binding_parametric_point":
            t_vals = tracker_values_at(sample_time)
            tracker_id = first_input(target_id, "tracker")
            axes_id = first_input(target_id, "axes")
            t_val = t_vals[tracker_id] if tracker_id in t_vals else 0.0
            x_val = _bounded_expression(parse_expression(t_p["x_expression"], {"t"}), {"t": t_val})
            y_val = _bounded_expression(parse_expression(t_p["y_expression"], {"t"}), {"t": t_val})
            return coordinates(axes_id, x_val, y_val) if axes_id in nodes else (x_val, y_val)
        if t_kind == "point_on_graph":
            t_vals = tracker_values_at(sample_time)
            tracker_id = first_input(target_id, "tracker")
            axes_id = first_input(target_id, "axes")
            x_val = t_vals[tracker_id] if tracker_id in t_vals else 0.0
            y_val = _expression(parse_expression(t_p["expression"], {"x"}), {"x": x_val})
            return coordinates(axes_id, x_val, y_val)
        probe = geometry[target_id].clone()
        for action in primary_actions.get(target_id, []):
            if sample_time < action.start:
                continue
            alpha = _progress(action.start, action.duration, sample_time, action.easing)
            ap = nodes[action.node_id].parameters
            if action.kind in {"shift", "move_to"}:
                ox, oy = (0.0, 0.0) if action.kind == "shift" else probe.center()
                probe.transform((1.0, 0.0, 0.0, 1.0), ((float(ap["x"]) - ox) * alpha, (float(ap["y"]) - oy) * alpha))
            elif action.kind == "move_along_path":
                path_id = first_input(action.node_id, "path")
                if path_id and kinds.get(path_id) in PATH_KINDS:
                    model = analytic_path(ir, path_id)
                    px, py = model.position(alpha * model.duration)
                    cx, cy = probe.center()
                    probe.transform((1.0, 0.0, 0.0, 1.0), (px - cx, py - cy))
            elif action.kind in {"scale", "rotate"}:
                cx, cy = probe.center()
                if action.kind == "scale":
                    factor = 1.0 + (float(ap["factor"]) - 1.0) * alpha
                    matrix = (factor, 0.0, 0.0, factor)
                else:
                    angle = float(ap["angle"]) * alpha
                    cosine, sine = math.cos(angle), math.sin(angle)
                    matrix = (cosine, -sine, sine, cosine)
                a, b, c, d = matrix
                probe.transform(matrix, (cx - a * cx - b * cy, cy - c * cx - d * cy))
            elif action.kind == "apply_matrix":
                m = ap["matrix"]
                a = 1.0 + (float(m[0][0]) - 1.0) * alpha
                b = float(m[0][1]) * alpha
                c = float(m[1][0]) * alpha
                d = 1.0 + (float(m[1][1]) - 1.0) * alpha
                probe.transform((a, b, c, d), (0.0, 0.0))
        return probe.center()

    # Build deferred deterministic TracedPath objects (seek-direction independent!).
    for trace_id in deferred_traces:
        p = nodes[trace_id].parameters
        source_id = first_input(trace_id, "object")
        if source_id is None or source_id not in geometry:
            warn(trace_id, "binding_trace_path", "stateful", "Trace Path requires a supported source object.")
            continue
        try:
            trace_actions = primary_actions.get(trace_id, [])
            trace_start = trace_actions[0].start if trace_actions and trace_actions[0].kind in _INTRODUCERS else 0.0
            trail_seconds = float(p.get("trail_seconds", 0.0))
            window_start = max(trace_start, time - trail_seconds) if trail_seconds > 0.0 else trace_start
            if time <= window_start + 1e-9:
                pt = sample_object_center(source_id, time)
                trace_pts = [pt, (pt[0] + 1e-4, pt[1])]
            else:
                steps = 96
                sample_times = [window_start + (time - window_start) * i / steps for i in range(steps + 1)]
                for action in flat_actions:
                    for boundary in (action.start, action.start + action.duration):
                        if window_start + 1e-9 < boundary < time - 1e-9:
                            sample_times.append(boundary)
                sample_times.sort()
                deduped: list[float] = []
                for st in sample_times:
                    if not deduped or st - deduped[-1] > 1e-9:
                        deduped.append(st)
                if history is None:
                    trace_pts = [sample_object_center(source_id, st) for st in deduped]
                else:
                    # These two probes compute centers from the IR and sample time only. Other
                    # sources clone the base geometry constructed for this outer playhead.
                    base = b"" if kinds[source_id] in {"point_on_graph", "binding_parametric_point"} else _trace_base_key(geometry[source_id])
                    trace_pts = history.centers(generation, source_id, base, deduped, sample_object_center)
            geometry[trace_id] = _Geometry(
                paths=[trace_pts],
                closed=False,
                fill=0.0,
                stroke=1.0,
                color=str(p["color"]),
                fidelity="exact",
            )
        except (ValueError, ArithmeticError, KeyError) as error:
            warn(trace_id, "binding_trace_path", "stateful", str(error))

    base_geometry = {node_id: shape.clone() for node_id, shape in geometry.items()}

    # Track when replacement transform targets become visible.
    replaced_reveal_time: dict[str, float] = {}
    for dst_id, incoming_transforms in transform_targets.items():
        for action in incoming_transforms:
            if action.kind in _REPLACERS:
                end_t = action.start + action.duration
                if dst_id not in replaced_reveal_time or end_t < replaced_reveal_time[dst_id]:
                    replaced_reveal_time[dst_id] = end_t

    objects: list[EvaluatedObject] = []
    for node_id in ordered_ids:
        if node_id not in geometry:
            continue
        shape = geometry[node_id]
        actions = primary_actions.get(node_id, [])
        if node_id in frozen_objects:
            shape.fidelity = "frozen"

        if actions:
            first_kind = actions[0].kind
            if first_kind in _INTRODUCERS:
                visible = False
            elif node_id in replaced_reveal_time and actions[0].start >= replaced_reveal_time[node_id]:
                visible = time >= replaced_reveal_time[node_id]
            else:
                visible = True
        elif node_id in replaced_reveal_time:
            visible = time >= replaced_reveal_time[node_id]
        else:
            visible = False

        for action in actions:
            if time < action.start:
                continue
            kind, p = action.kind, nodes[action.node_id].parameters
            alpha = _progress(action.start, action.duration, time, action.easing)
            if kind not in _ACTIONS:
                shape.fidelity = "frozen"
                continue
            if kinds[node_id] == "point_on_graph" and kind not in {"fade_in", "fade_out", "create", "uncreate"}:
                warn(action.node_id, kind, "stateful", "Transforms on a live point need a Manim frame.")
                shape.fidelity = "frozen"
                continue
            try:
                if kind in {"shift", "move_to"}:
                    x, y = (0.0, 0.0) if kind == "shift" else shape.center()
                    shape.transform((1.0, 0.0, 0.0, 1.0), ((float(p["x"]) - x) * alpha, (float(p["y"]) - y) * alpha))
                elif kind == "move_along_path":
                    path_id = first_input(action.node_id, "path")
                    if path_id is None or kinds.get(path_id) not in PATH_KINDS:
                        shape.fidelity = "frozen"
                        continue
                    model = analytic_path(ir, path_id)
                    px, py = model.position(alpha * model.duration)
                    x, y = shape.center()
                    shape.transform((1.0, 0.0, 0.0, 1.0), (px - x, py - y))
                elif kind in {"scale", "rotate"}:
                    x, y = shape.center()
                    if kind == "scale":
                        factor = 1.0 + (float(p["factor"]) - 1.0) * alpha
                        matrix = (factor, 0.0, 0.0, factor)
                    else:
                        angle = float(p["angle"]) * alpha
                        cosine, sine = math.cos(angle), math.sin(angle)
                        matrix = (cosine, -sine, sine, cosine)
                    a, b, c, d = matrix
                    shape.transform(matrix, (x - a * x - b * y, y - c * x - d * y))
                elif kind == "apply_matrix":
                    m = p["matrix"]
                    a = 1.0 + (float(m[0][0]) - 1.0) * alpha
                    b = float(m[0][1]) * alpha
                    c = float(m[1][0]) * alpha
                    d = 1.0 + (float(m[1][1]) - 1.0) * alpha
                    shape.transform((a, b, c, d), (0.0, 0.0))
                elif kind == "fade_in":
                    visible = True
                    shape.stroke = alpha * (shape.base_stroke if shape.base_stroke is not None else 1.0)
                    shape.fill = shape.fill * alpha
                elif kind == "fade_out":
                    visible = alpha < 1.0
                    if visible:
                        shape.stroke *= 1.0 - alpha
                        shape.fill *= 1.0 - alpha
                elif kind in {"create", "write"}:
                    if kinds[node_id] == "binding_trace_path":
                        visible = alpha > 0.0
                        shape.stroke = alpha
                        shape.fill = 0.0
                    elif alpha <= 0.0:
                        visible = False
                        shape.stroke = 0.0
                        shape.fill = 0.0
                    elif alpha < 1.0:
                        visible = True
                        trimmed = _trim_paths(shape.paths, shape.closed, 0.0, alpha)
                        if trimmed:
                            shape.paths = trimmed
                            shape.closed = False
                        shape.stroke = shape.base_stroke if shape.base_stroke is not None else 1.0
                        fill_gate = max(0.0, (alpha - 0.5) * 2.0) if kind == "create" else max(0.0, (alpha - 0.35) / 0.65)
                        shape.fill = (shape.base_fill if shape.base_fill is not None else shape.fill) * fill_gate
                    else:
                        visible = True
                        shape.stroke = shape.base_stroke if shape.base_stroke is not None else 1.0
                        shape.fill = shape.base_fill if shape.base_fill is not None else shape.fill
                elif kind == "uncreate":
                    if kinds[node_id] == "binding_trace_path":
                        visible = alpha < 1.0
                        if visible:
                            shape.stroke *= 1.0 - alpha
                    elif alpha >= 1.0:
                        visible = False
                    elif alpha > 0.0:
                        visible = True
                        trimmed = _trim_paths(shape.paths, shape.closed, 0.0, 1.0 - alpha)
                        if trimmed:
                            shape.paths = trimmed
                            shape.closed = False
                        shape.fill *= max(0.0, 1.0 - 2.0 * alpha)
                elif kind == "motion_draw_border_then_fill":
                    if alpha <= 0.0:
                        visible = False
                        shape.stroke = 0.0
                        shape.fill = 0.0
                    elif alpha <= 0.5:
                        visible = True
                        trimmed = _trim_paths(shape.paths, shape.closed, 0.0, alpha * 2.0)
                        if trimmed:
                            shape.paths = trimmed
                            shape.closed = False
                        shape.stroke = shape.base_stroke if shape.base_stroke is not None else 1.0
                        shape.fill = 0.0
                    elif alpha < 1.0:
                        visible = True
                        shape.stroke = shape.base_stroke if shape.base_stroke is not None else 1.0
                        target_fill = shape.base_fill if shape.base_fill is not None else shape.fill
                        shape.fill = target_fill * ((alpha - 0.5) * 2.0)
                    else:
                        visible = True
                        shape.stroke = shape.base_stroke if shape.base_stroke is not None else 1.0
                        shape.fill = shape.base_fill if shape.base_fill is not None else shape.fill
                elif kind == "grow":
                    if alpha <= 0.0:
                        visible = False
                        shape.stroke = 0.0
                        shape.fill = 0.0
                    else:
                        visible = True
                        shape.stroke = shape.base_stroke if shape.base_stroke is not None else 1.0
                        shape.fill = shape.base_fill if shape.base_fill is not None else shape.fill
                        if alpha < 1.0:
                            cx, cy = shape.center()
                            factor = max(alpha, 1e-4)
                            shape.transform((factor, 0.0, 0.0, factor), (cx - factor * cx, cy - factor * cy))
                elif kind == "motion_grow_arrow":
                    if alpha <= 0.0:
                        visible = False
                        shape.stroke = 0.0
                        shape.fill = 0.0
                    else:
                        visible = True
                        shape.stroke = shape.base_stroke if shape.base_stroke is not None else 1.0
                        shape.fill = shape.base_fill if shape.base_fill is not None else shape.fill
                        if alpha < 1.0:
                            anchor = shape.paths[0][0] if shape.paths and shape.paths[0] else shape.center()
                            factor = max(alpha, 1e-4)
                            shape.transform((factor, 0.0, 0.0, factor), (anchor[0] * (1.0 - factor), anchor[1] * (1.0 - factor)))
                elif kind == "motion_animate_style":
                    shape.color = _color(shape.color, str(p["color"]), alpha)
                    shape.fill += (float(p["fill_opacity"]) - shape.fill) * alpha
                    shape.base_fill = shape.fill
                elif kind in _TRANSFORMS:
                    dst_id = first_input(action.node_id, "target")
                    dst_geom = base_geometry.get(dst_id) if dst_id else None
                    if dst_geom is None:
                        warn(action.node_id, kind, "unsupported", "Transform target needs a Manim frame.")
                        shape.fidelity = "frozen"
                        continue
                    if alpha >= 1.0:
                        if kind in _REPLACERS:
                            visible = False
                        else:
                            shape.paths = [[pt for pt in path] for path in dst_geom.paths]
                            shape.closed = dst_geom.closed
                            shape.color = dst_geom.color
                            shape.fill = dst_geom.fill
                            shape.stroke = dst_geom.stroke
                            shape.base_fill = dst_geom.fill
                            shape.base_stroke = dst_geom.stroke
                            if dst_geom.fidelity == "approximate":
                                shape.fidelity = "approximate"
                    elif alpha > 0.0:
                        visible = True
                        shape.paths = _morph_paths(shape.paths, shape.closed, dst_geom.paths, dst_geom.closed, alpha)
                        shape.closed = False
                        shape.color = _color(shape.color, dst_geom.color, alpha)
                        shape.fill += (dst_geom.fill - shape.fill) * alpha
                        shape.stroke += (dst_geom.stroke - shape.stroke) * alpha
                        if kind == "transform_matching_tex" or dst_geom.fidelity == "approximate":
                            shape.fidelity = "approximate"
                elif kind == "indicate":
                    pulse = math.sin(math.pi * alpha)
                    if pulse > 1e-6:
                        cx, cy = shape.center()
                        factor = 1.0 + 0.2 * pulse
                        shape.transform((factor, 0.0, 0.0, factor), (cx - factor * cx, cy - factor * cy))
                        shape.color = _color(shape.color, _HIGHLIGHT_GOLD, pulse)
                elif kind == "circumscribe":
                    pulse = math.sin(math.pi * alpha)
                    if 0.0 < alpha < 1.0 and pulse > 1e-6:
                        if shape.fill <= 1e-6 and not shape.closed:
                            left, bottom, right, top = shape.bounds()
                            pad = 0.14
                            box = [_box_path(left - pad, bottom - pad, right + pad, top + pad)]
                            trimmed_box = _trim_paths(box, True, max(0.0, alpha * 2.0 - 1.0), min(1.0, alpha * 2.0))
                            shape.paths = [*shape.paths, *trimmed_box]
                            shape.color = _color(shape.color, _HIGHLIGHT_GOLD, 0.4 * pulse)
                        else:
                            cx, cy = shape.center()
                            factor = 1.0 + 0.08 * pulse
                            shape.transform((factor, 0.0, 0.0, factor), (cx - factor * cx, cy - factor * cy))
                            shape.color = _color(shape.color, _HIGHLIGHT_GOLD, 0.65 * pulse)
                elif kind == "motion_apply_pointwise_function":
                    if alpha > 0.0:
                        x_tree = parse_expression(p["x_expression"], {"x", "y"})
                        y_tree = parse_expression(p["y_expression"], {"x", "y"})
                        subdivided = _subdivide_paths(shape.paths, shape.closed)
                        deformed: list[list[Point]] = []
                        for path in subdivided:
                            out_path: list[Point] = []
                            for px, py in path:
                                tx = _expression(x_tree, {"x": px, "y": py})
                                ty = _expression(y_tree, {"x": px, "y": py})
                                out_path.append((px + (tx - px) * alpha, py + (ty - py) * alpha))
                            deformed.append(out_path)
                        shape.paths = deformed
                elif kind == "motion_apply_complex_function":
                    if alpha > 0.0:
                        z_tree = parse_expression(p["expression"], {"z"})
                        subdivided = _subdivide_paths(shape.paths, shape.closed)
                        deformed = []
                        for path in subdivided:
                            out_path = []
                            for px, py in path:
                                w = _complex_expression(z_tree, complex(px, py))
                                out_path.append((px + (w.real - px) * alpha, py + (w.imag - py) * alpha))
                            deformed.append(out_path)
                        shape.paths = deformed
            except (ValueError, ArithmeticError, KeyError) as error:
                warn(action.node_id, kind, "unsupported", str(error))
                shape.fidelity = "frozen"

        bounds = shape.bounds()
        if not all(math.isfinite(value) and abs(value) <= 10**9 for value in bounds):
            warn(node_id, kinds[node_id], "unsupported", "Geometry exceeds approximate preview's coordinate range.")
            continue
        placement = _frame_placement(bounds, frame_width, frame_height, visible, max(shape.fill, shape.stroke))
        objects.append(
            EvaluatedObject(
                nodeId=node_id,
                paths=shape.paths,
                closed=shape.closed,
                bounds=bounds,
                position=shape.center(),
                transform=shape.affine,
                color=shape.color,
                fillOpacity=shape.fill,
                strokeOpacity=shape.stroke,
                visible=visible,
                framePlacement=placement,
                fidelity=shape.fidelity,
            )
        )

    partial = bool(warnings) and any(obj.fidelity != "unavailable" for obj in objects)
    return EvaluatedScene(
        supported=not warnings,
        partial=partial,
        time=time,
        duration=duration,
        irDigest=digest if digest is not None else ir.digest(),
        frameWidth=frame_width,
        frameHeight=frame_height,
        background=config["background"],
        objects=objects,
        warnings=warnings,
    )
