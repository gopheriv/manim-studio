"""Paths for Fast geometry: building them, cutting them and turning one into another. Nothing here knows about the scene."""
from __future__ import annotations

import math
import re
from typing import Any

Point = tuple[float, float]
Bounds = tuple[float, float, float, float]
Affine = tuple[float, float, float, float, float, float]


def move_point(matrix: Affine, point: Point) -> Point:
    a, b, c, d, x, y = matrix
    return a * point[0] + b * point[1] + x, c * point[0] + d * point[1] + y


def circle_points(cx: float, cy: float, rx: float, ry: float, segments: int = 64, *, reverse: bool = False) -> list[Point]:
    direction = -1.0 if reverse else 1.0
    return [(cx + rx * math.cos(direction * i * 2 * math.pi / segments),
             cy + ry * math.sin(direction * i * 2 * math.pi / segments)) for i in range(segments)]


def arc_points(radius: float, start_angle: float, angle: float, cx: float = 0.0, cy: float = 0.0) -> list[Point]:
    steps = max(16, min(128, int(math.ceil(abs(angle) * 24)) + 1))
    return [
        (cx + radius * math.cos(start_angle + angle * i / steps),
         cy + radius * math.sin(start_angle + angle * i / steps))
        for i in range(steps + 1)
    ]


def box_path(left: float, bottom: float, right: float, top: float) -> list[Point]:
    return [(left, bottom), (right, bottom), (right, top), (left, top)]


def arrow_paths(start: Point, end: Point, *, double: bool = False) -> list[list[Point]]:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        pts = circle_points(start[0], start[1], 0.065, 0.065, segments=16)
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


def axis_marks(low: float, high: float) -> list[float]:
    """Where Manim's ``Axes`` puts ticks: every unit but zero, and none under the arrowhead."""
    step = max(1, math.ceil((high - low) / 80.0))
    if low > 0 or high < 0:
        count = max(0, math.ceil((high - low) / step - 1e-9))
        return [low + index * step for index in range(count)]
    below = [-float(value) for value in range(step, math.floor(-low + 1e-6) + 1, step)]
    above = [float(value) for value in range(step, math.ceil(high), step)]
    return [*reversed(below), *above]


def axis_paths(start: Point, end: Point, marks: list[Point]) -> list[list[Point]]:
    """An axis with the arrowhead and ticks that Manim's ``Axes`` draws by default."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return [[start, end]]
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    tip, tick = min(0.35, length), 0.1
    base = (end[0] - tip * ux, end[1] - tip * uy)
    return [
        [start, base],
        *([(x - tick * nx, y - tick * ny), (x + tick * nx, y + tick * ny)] for x, y in marks),
        [
            end,
            (base[0] + tip / 2 * nx, base[1] + tip / 2 * ny),
            (base[0] - tip / 2 * nx, base[1] - tip / 2 * ny),
            end,
        ],
    ]


def dashed_line_paths(start: Point, end: Point, dash_length: float) -> list[list[Point]]:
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


def brace_paths(bounds: Bounds, direction: str) -> list[list[Point]]:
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


def text_dimensions(kind: str, p: dict[str, Any]) -> tuple[float, float]:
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


def beside_bounds(anchor: Bounds, direction: str, buff: float, width: float, height: float) -> Bounds:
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


def matrix_paths(rows: int, cols: int, cx: float = 0.0, cy: float = 0.0, *, prefix_width: float = 0.0) -> list[list[Point]]:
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


def polyline_segments(paths: list[list[Point]], closed: bool) -> list[list[Point]]:
    result: list[list[Point]] = []
    for path in paths:
        if len(path) < 2:
            continue
        if closed and path[0] != path[-1]:
            result.append([*path, path[0]])
        else:
            result.append(list(path))
    return result


def trim_paths(paths: list[list[Point]], closed: bool, start_frac: float, end_frac: float) -> list[list[Point]]:
    if end_frac <= start_frac + 1e-9:
        return []
    if start_frac <= 1e-9 and end_frac >= 1.0 - 1e-9:
        return [[pt for pt in path] for path in paths]
    polylines = polyline_segments(paths, closed)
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


def resample_polyline(poly: list[Point], count: int) -> list[Point]:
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


def morph_paths(
    src_paths: list[list[Point]],
    src_closed: bool,
    dst_paths: list[list[Point]],
    dst_closed: bool,
    alpha: float,
) -> list[list[Point]]:
    src = polyline_segments(src_paths, src_closed)
    dst = polyline_segments(dst_paths, dst_closed)
    if not src or not dst:
        return [[pt for pt in path] for path in (dst_paths if alpha >= 0.5 else src_paths)]
    n = max(len(src), len(dst))
    src_padded = [src[min(i, len(src) - 1)] for i in range(n)]
    dst_padded = [dst[min(i, len(dst) - 1)] for i in range(n)]
    samples = 48 if n <= 4 else 24
    morphed: list[list[Point]] = []
    for s_poly, d_poly in zip(src_padded, dst_padded, strict=True):
        s_pts = resample_polyline(s_poly, samples)
        d_pts = resample_polyline(d_poly, samples)
        morphed.append([
            (sx + (dx - sx) * alpha, sy + (dy - sy) * alpha)
            for (sx, sy), (dx, dy) in zip(s_pts, d_pts, strict=True)
        ])
    return morphed


def subdivide_paths(paths: list[list[Point]], closed: bool, max_step: float = 0.15) -> list[list[Point]]:
    out: list[list[Point]] = []
    total_pts = 0
    for poly in polyline_segments(paths, closed):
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


def point_and_tangent_at_proportion(paths: list[list[Point]], closed: bool, alpha: float) -> tuple[Point, Point]:
    polylines = polyline_segments(paths, closed)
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
