"""Visual Twin: a fast, Manim-free simulation of a scene at quantized times, run before any render.

Unlike the approximate preview (``scene_evaluator``), which only draws a fully supported subset, the twin estimates
every block it can (shapes, axes, text and formula boxes from their parameters) and degrades per object: blocks it
cannot size are listed as coverage gaps, never as passes. Visibility follows the compiler's rules: introduced
objects appear when their Create/Write/FadeIn/Grow starts, other animated objects are on screen from t=0, transform
targets appear when the transform ends, and objects no animation uses are never shown.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import Field

from ..analytic_motion import analytic_path
from ..bindings import live_objects
from ..catalog.animation_compiler import MOTION_INTRODUCERS, MOTION_TARGETS
from ..compiler import follow_anchors, lower_scene
from ..ir import AnimationSceneIR
from ..placement import placement_affine
from ..registry import ANALYTIC_PATH_KINDS, COMPONENT_BY_ID
from ..scene_evaluator import evaluate_scene, preview_support
from ..schemas import GraphNode, GraphRequest, StrictModel, ValidationIssue, preset_pixel_dimensions
from ..spatial_geometry import SPATIAL_SHAPES

Bounds = tuple[float, float, float, float]  # left, bottom, right, top in scene units
TwinCode = Literal["twin.offscreen", "twin.clipped", "twin.overlap", "twin.empty_frame", "twin.never_visible", "twin.too_small"]

QUANTUM_SECONDS = 0.25
MAX_SAMPLES = 400
EDGE_MARGIN = 0.05
INTRODUCERS = {"create", "write", "fade_in", "grow"} | MOTION_INTRODUCERS
REMOVERS = {"fade_out", "uncreate"}
TRANSFORMS = {"transform", "replacement_transform", "transform_matching_tex"} | MOTION_TARGETS
TEXT_KINDS = {"text", "formula", "math_terms", "text_bullet_list", "text_title", "text_callout"}
# Labels positioned from another object: (anchor input handle, default gap). They follow the anchor until shown.
ANCHORED_LABELS = {"text_point_label": ("point", 0.25), "text_coordinate_label": ("axes", 0.12)}
NON_VISUAL_KINDS = {"scalar_tracker"} | set(ANALYTIC_PATH_KINDS)
ADJUSTABLE = ("x", "y", "font_size", "radius", "width", "height", "side", "scale", "x_length", "y_length",
              "direction", "buff")


class TwinFinding(StrictModel):
    code: TwinCode
    severity: Literal["error", "warning"]
    time: float = Field(ge=0)
    node_id: str | None = Field(default=None, alias="nodeId")
    related_node_id: str | None = Field(default=None, alias="relatedNodeId")
    message: str
    resolution: str
    bounds: Bounds | None = None


class TwinGap(StrictModel):
    node_id: str = Field(alias="nodeId")
    reason: str


class TwinReport(StrictModel):
    version: Literal["m2m.twin.v1"] = "m2m.twin.v1"
    passed: bool
    duration: float
    frame_width: float = Field(alias="frameWidth")
    frame_height: float = Field(alias="frameHeight")
    samples: int
    quantum: float
    estimated_nodes: int = Field(alias="estimatedNodes")
    findings: list[TwinFinding]
    gaps: list[TwinGap]


@dataclass
class _Window:
    start: float
    end: float
    kind: str
    node_id: str
    params: dict[str, Any]


@dataclass
class _Object:
    node_id: str
    kind: str
    name: str
    base: Bounds
    text: bool
    appear: float | None = None
    vanish: float | None = None
    motions: list[_Window] = field(default_factory=list)
    morph: tuple[float, Bounds] | None = None  # after a Transform, the object takes its target's shape

    def bounds_at(self, time: float) -> Bounds:
        left, bottom, right, top = self.morph[1] if self.morph and time >= self.morph[0] else self.base
        for motion in self.motions:
            if time <= motion.start:
                continue
            alpha = 1.0 if time >= motion.end else (time - motion.start) / max(motion.end - motion.start, 1e-9)
            cx, cy = (left + right) / 2, (bottom + top) / 2
            p = motion.params
            if motion.kind == "shift":
                dx, dy = _num(p.get("x")) * alpha, _num(p.get("y")) * alpha
            elif motion.kind == "move_to":
                dx, dy = (_num(p.get("x"), cx) - cx) * alpha, (_num(p.get("y"), cy) - cy) * alpha
            elif motion.kind == "scale":
                factor = 1 + (_num(p.get("factor"), 1) - 1) * alpha
                half_w, half_h = (right - left) / 2 * factor, (top - bottom) / 2 * factor
                left, bottom, right, top = cx - half_w, cy - half_h, cx + half_w, cy + half_h
                continue
            elif motion.kind == "path" and "position" in p:
                px, py = p["position"](alpha)
                dx, dy = px - cx, py - cy
            else:
                continue
            left, bottom, right, top = left + dx, bottom + dy, right + dx, top + dy
        return left, bottom, right, top

    def visible_at(self, time: float) -> bool:
        return self.appear is not None and time >= self.appear and (self.vanish is None or time < self.vanish)


def _num(value: Any, default: float = 0.0) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value) else default


def _box(cx: float, cy: float, width: float, height: float) -> Bounds:
    return cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2


def _text_box(kind: str, p: dict[str, Any]) -> Bounds:
    """Rough Manim text metrics: about 0.24 units per character and 0.42 units per line at font size 48."""
    scale = _num(p.get("font_size"), 48 if kind in {"formula", "math_terms"} else 36) / 48
    if kind == "formula":
        tex = str(p.get("tex", ""))
        tall = 1.8 if "\\frac" in tex or "\\int" in tex or "\\sum" in tex else 1.0
        # Each TeX command renders as roughly one glyph; braces and sub/superscript markers render nothing.
        glyphs = len(re.sub(r"[{}^_\s]", "", re.sub(r"\\[a-zA-Z]+", "x", tex)))
        width, height = 0.24 * scale * max(glyphs, 1), 0.55 * scale * tall
    elif kind == "math_terms":
        terms = p.get("terms") if isinstance(p.get("terms"), list) else []
        width, height = 0.26 * scale * max(sum(len(str(term)) for term in terms) + len(terms), 1), 0.55 * scale
    elif kind == "text_bullet_list":
        items = p.get("items") if isinstance(p.get("items"), list) else []
        width = 0.22 * scale * (max((len(str(item)) for item in items), default=1) + 2)
        height = 0.5 * scale * max(len(items), 1)
    elif kind == "text_title":
        return _box(0, 3.4, 0.3 * max(len(str(p.get("text", ""))), 1), 0.6)
    else:
        width, height = 0.22 * scale * max(len(str(p.get("text", ""))), 1), 0.42 * scale
    return _box(_num(p.get("x")), _num(p.get("y")), width, height)


def _label_size(text: str) -> tuple[float, float]:
    """Manim Text at its default size, measured: about 0.3 units per character and 0.6 units tall."""
    return 0.3 * max(len(text), 1), 0.6


def _beside(anchor: Bounds, direction: str, buff: float, width: float, height: float) -> Bounds:
    left, bottom, right, top = anchor
    cx, cy = (left + right) / 2, (bottom + top) / 2
    if direction == "up":
        return _box(cx, top + buff + height / 2, width, height)
    if direction == "left":
        return _box(left - buff - width / 2, cy, width, height)
    if direction == "right":
        return _box(right + buff + width / 2, cy, width, height)
    return _box(cx, bottom - buff - height / 2, width, height)


def _union(first: Bounds, second: Bounds) -> Bounds:
    return min(first[0], second[0]), min(first[1], second[1]), max(first[2], second[2]), max(first[3], second[3])


def _axes_box(p: dict[str, Any]) -> Bounds:
    return _box(_num(p.get("x")), _num(p.get("y")), _num(p.get("x_length"), 10), _num(p.get("y_length"), 6))


def _base_bounds(kind: str, p: dict[str, Any], axes: Bounds | None) -> Bounds | None:
    if kind in TEXT_KINDS:
        return _text_box(kind, p)
    if kind in {"circle", "dot"}:
        radius = _num(p.get("radius"), 0.08 if kind == "dot" else 1.0)
        return _box(_num(p.get("x")), _num(p.get("y")), 2 * radius, 2 * radius)
    if kind == "ellipse":
        return _box(_num(p.get("x")), _num(p.get("y")), _num(p.get("width"), 2), _num(p.get("height"), 1))
    if kind == "square":
        side = _num(p.get("side"), 2)
        return _box(_num(p.get("x")), _num(p.get("y")), side, side)
    if kind == "rectangle":
        return _box(_num(p.get("x")), _num(p.get("y")), _num(p.get("width"), 4), _num(p.get("height"), 2))
    if kind == "polygon" and isinstance(p.get("vertices"), list) and p["vertices"]:
        xs = [_num(point[0]) for point in p["vertices"] if isinstance(point, list) and len(point) >= 2]
        ys = [_num(point[1]) for point in p["vertices"] if isinstance(point, list) and len(point) >= 2]
        return (min(xs), min(ys), max(xs), max(ys)) if xs else None
    if kind == "line" and isinstance(p.get("start"), list) and isinstance(p.get("end"), list):
        (x1, y1), (x2, y2) = p["start"][:2], p["end"][:2]
        return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)
    if kind in {"axes", "number_plane"}:
        return _axes_box(p)
    if axes is not None:
        # Plots, areas and markers drawn on axes stay within the axes' box.
        return axes
    return None


def _moved(bounds: Bounds, matrix: tuple[float, float, float, float, float, float]) -> Bounds:
    a, b, c, d, x, y = matrix
    corners = [(a * px + b * py + x, c * px + d * py + y) for px in (bounds[0], bounds[2]) for py in (bounds[1], bounds[3])]
    return min(p[0] for p in corners), min(p[1] for p in corners), max(p[0] for p in corners), max(p[1] for p in corners)


def _drawn_flat(kind: str) -> bool:
    """Fast geometry has its size. How large a 3D block looks depends on the camera, which this check does not follow."""
    return kind not in SPATIAL_SHAPES and preview_support(kind, "object") != "native"


def unsized_components() -> list[str]:
    """Visual blocks whose size the twin cannot estimate from parameters; scenes using them report a coverage gap."""
    unsized = []
    for component in COMPONENT_BY_ID.values():
        kind = component["kind"]
        if component["executionBehavior"] != "object" or kind in NON_VISUAL_KINDS or kind in ANCHORED_LABELS:
            continue
        if not any(port["type"] == "mobject" for port in component["outputs"]):
            continue
        defaults = {name: spec["default"] for name, spec in component["parameters"].items()}
        on_axes = any(port["id"] == "axes" for port in component["inputs"])
        if _base_bounds(kind, defaults, (-1.0, -1.0, 1.0, 1.0) if on_axes else None) is None and not _drawn_flat(kind):
            unsized.append(component["id"])
    return unsized


def _frame(ir: AnimationSceneIR) -> tuple[float, float]:
    config = ir.config
    frame_width = config.frame_width
    for node in ir.nodes:
        if COMPONENT_BY_ID[node.component_id]["kind"] == "scene_configure_camera":
            frame_width = _num(node.parameters.get("frame_width"), frame_width)
    pixel_width, pixel_height = preset_pixel_dimensions(config.quality)
    if config.pixel_width and config.pixel_height:
        pixel_width, pixel_height = config.pixel_width, config.pixel_height
    return frame_width, frame_width / (pixel_width / pixel_height)


def _overlap(a: Bounds, b: Bounds) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    return width * height if width > 0 and height > 0 else 0.0


def _area(bounds: Bounds) -> float:
    return max(bounds[2] - bounds[0], 1e-6) * max(bounds[3] - bounds[1], 1e-6)


@dataclass
class _Simulation:
    objects: dict[str, _Object]
    windows: list[_Window]
    duration: float
    gaps: list[TwinGap]
    morph_targets: set[str | None]


@dataclass(frozen=True)
class FrameObject:
    """A block the twin shows at one time, with its estimated bounds in scene units."""
    node_id: str
    kind: str
    text: bool
    bounds: Bounds


def frame_objects(ir: AnimationSceneIR, times: list[float]) -> tuple[dict[float, list[FrameObject]], list[str], tuple[float, float]]:
    """The blocks the twin shows at each time, the visual blocks it cannot place (gaps), and the frame size in scene units."""
    simulation = _simulate(ir)
    visible = {time: [FrameObject(obj.node_id, obj.kind, obj.text, obj.bounds_at(time))
                      for obj in simulation.objects.values() if obj.visible_at(time)] for time in times}
    behaviors = {node.id: node.behavior for node in ir.nodes}
    unplaced = [gap.node_id for gap in simulation.gaps if behaviors.get(gap.node_id) == "object"]
    return visible, list(dict.fromkeys(unplaced)), _frame(ir)


def _simulate(ir: AnimationSceneIR) -> _Simulation:
    """Every block the twin can estimate, with its visibility window and motions."""
    kinds = {node.id: COMPONENT_BY_ID[node.component_id]["kind"] for node in ir.nodes}
    names = {node.id: COMPONENT_BY_ID[node.component_id]["name"] for node in ir.nodes}
    params = {node.id: dict(node.parameters) for node in ir.nodes}
    placements = {node.id: node.placement for node in ir.nodes}
    behaviors = {node.id: node.behavior for node in ir.nodes}
    inputs: dict[tuple[str, str], list[str]] = {}
    for connection in sorted(ir.connections, key=lambda item: item.order):
        inputs.setdefault((connection.target.node_id, connection.target.handle), []).append(connection.source.node_id)

    def source(node_id: str, handle: str) -> str | None:
        found = inputs.get((node_id, handle))
        return found[0] if found else None

    # Event windows, with group children inheriting their owner's window.
    windows: list[_Window] = []
    timed = {event.node_id: (event.start, event.start + event.duration) for event in ir.events}

    def collect(node_id: str, start: float, end: float, depth: int = 0) -> None:
        children = inputs.get((node_id, "steps"), [])
        if children and depth < 8:
            for child in children:
                collect(child, start, end, depth + 1)
            return
        windows.append(_Window(start, end, kinds[node_id], node_id, params[node_id]))

    for node_id, (start, end) in timed.items():
        collect(node_id, start, end)
    windows.sort(key=lambda item: (item.start, item.node_id))
    duration = max((end for _, end in timed.values()), default=0.0)

    gaps: list[TwinGap] = []
    objects: dict[str, _Object] = {}
    drawn: dict[str, Bounds] | None = None
    live = live_objects([node.id for node in ir.nodes if node.bindings],
                        {node_id: {item for (owner, _), items in inputs.items() if owner == node_id for item in items}
                         for node_id in kinds if behaviors[node_id] == "object"})
    anchored: dict[str, str] = {}
    for node_id, kind in kinds.items():
        if behaviors[node_id] != "object" or kind in NON_VISUAL_KINDS:
            continue
        if node_id in live:
            gaps.append(TwinGap(nodeId=node_id, reason=f"{names[node_id]}: it follows an expression, so its size and position need a rendered frame."))
            continue
        if kind in ANCHORED_LABELS and (anchor_id := source(node_id, ANCHORED_LABELS[kind][0])):
            # Placed once the anchor's position at the label's first appearance is known (below).
            anchored[node_id] = anchor_id
            objects[node_id] = _Object(node_id, kind, names[node_id], (0.0, 0.0, 0.0, 0.0), True)
            continue
        axes_id = source(node_id, "axes")
        axes = _axes_box(params[axes_id]) if axes_id and kinds.get(axes_id) in {"axes", "number_plane"} else None
        if axes is not None and placements.get(axes_id) is not None:
            axes = _moved(axes, placement_affine(placements[axes_id], axes))
        base = _base_bounds(kind, params[node_id], axes)
        if base is None and _drawn_flat(kind):
            if drawn is None:
                # What Fast geometry draws before any animation. Placements are already part of it.
                drawn = {item.node_id: item.bounds for item in evaluate_scene(ir.model_copy(update={"events": ()}), 0).objects}
            if node_id in drawn:
                objects[node_id] = _Object(node_id, kind, names[node_id], drawn[node_id], kind in TEXT_KINDS)
                continue
        if base is None:
            gaps.append(TwinGap(nodeId=node_id, reason=f"{names[node_id]}: size and position need a rendered frame."))
            continue
        if placements.get(node_id) is not None:
            base = _moved(base, placement_affine(placements[node_id], base))
        objects[node_id] = _Object(node_id, kind, names[node_id], base, kind in TEXT_KINDS)

    used = {source_id for window in windows for key, sources in inputs.items() if key[0] == window.node_id
            for source_id in sources}
    for window in windows:
        target = source(window.node_id, "object")
        obj = objects.get(target) if target else None
        if window.kind in TRANSFORMS:
            morph_target = source(window.node_id, "target")
            if obj is not None and morph_target in objects:
                if window.kind == "replacement_transform" or window.kind in MOTION_TARGETS:
                    obj.vanish = window.end if obj.vanish is None else obj.vanish
                    target_obj = objects[morph_target]
                    target_obj.appear = window.end if target_obj.appear is None else target_obj.appear
                else:
                    obj.morph = (window.end, objects[morph_target].base)
            continue
        if obj is None:
            continue
        if window.kind in INTRODUCERS and obj.appear is None:
            obj.appear = window.start
        elif window.kind in REMOVERS:
            obj.vanish = window.end if obj.vanish is None else min(obj.vanish, window.end)
        elif window.kind in {"shift", "move_to", "scale"}:
            obj.motions.append(window)
        elif window.kind == "move_along_path":
            path_id = source(window.node_id, "path")
            if path_id and kinds.get(path_id) in ANALYTIC_PATH_KINDS:
                try:
                    model = analytic_path(ir, path_id)
                    obj.motions.append(_Window(window.start, window.end, "path", window.node_id,
                                               {"position": lambda alpha, model=model: model.position(alpha * model.duration)}))
                except (ValueError, ArithmeticError, KeyError):
                    gaps.append(TwinGap(nodeId=window.node_id, reason="This motion path needs a rendered frame."))
            else:
                gaps.append(TwinGap(nodeId=window.node_id, reason="This motion path needs a rendered frame."))
    # A block drawn on axes that moved before it appears follows them there, as the compiled scene does.
    try:
        followers = follow_anchors(lower_scene(ir))
    except (KeyError, ValueError):
        followers = {}
    for node_id, (anchor_id, until) in followers.items():
        follower, anchor = objects.get(node_id), objects.get(anchor_id)
        if follower is None or anchor is None:
            continue
        for motion in [motion for motion in anchor.motions if motion.end <= until and motion.kind != "scale"]:
            before, after = anchor.bounds_at(motion.start), anchor.bounds_at(motion.end)
            follower.motions.append(_Window(motion.start, motion.end, "shift", node_id, {
                "x": (after[0] + after[2] - before[0] - before[2]) / 2, "y": (after[1] + after[3] - before[1] - before[3]) / 2}))
        follower.motions.sort(key=lambda motion: motion.start)
    for node_id, obj in objects.items():
        if obj.appear is None and node_id in used and not any(
                window.kind in INTRODUCERS and source(window.node_id, "object") == node_id for window in windows):
            consumed = any(window.kind in TRANSFORMS and source(window.node_id, "target") == node_id for window in windows)
            if not consumed:
                obj.appear = 0.0  # used without an introducer: the compiler adds it at the start

    def place(node_id: str, depth: int = 0) -> bool:
        """Position an anchored label beside its anchor as it is when the label first appears."""
        anchor = objects.get(anchored[node_id])
        if anchor is None or depth > 8 or (anchor.node_id in anchored and not place(anchor.node_id, depth + 1)):
            return False
        p, kind, label = params[node_id], kinds[node_id], objects[node_id]
        moment = label.appear if label.appear is not None else 0.0
        width, height = _label_size(str(p.get("label", "")))
        default_gap = ANCHORED_LABELS[kind][1]
        if kind == "text_point_label":
            label.base = _beside(anchor.bounds_at(moment), str(p.get("direction", "right")), _num(p.get("buff"), default_gap), width, height)
        else:
            axes = params[anchor.node_id]
            left, bottom, right, top = anchor.bounds_at(moment)
            x_min, x_max = _num(axes.get("x_min"), -5), _num(axes.get("x_max"), 5)
            y_min, y_max = _num(axes.get("y_min"), -3), _num(axes.get("y_max"), 3)
            px = (left + right) / 2 + (_num(p.get("x")) - (x_min + x_max) / 2) * (right - left) / max(x_max - x_min, 1e-9)
            py = (bottom + top) / 2 + (_num(p.get("y")) - (y_min + y_max) / 2) * (top - bottom) / max(y_max - y_min, 1e-9)
            dot = _box(px, py, 0.16, 0.16)
            label.base = _union(dot, _beside(dot, str(p.get("direction", "up")), default_gap, width, height))
        return True

    for node_id in anchored:
        if node_id in objects and not place(node_id):
            del objects[node_id]
            gaps.append(TwinGap(nodeId=node_id, reason=f"{names[node_id]}: its anchor needs a rendered frame."))
    # A Transform target is never added itself: the source takes its shape, so its content is still shown.
    morph_targets = {source(window.node_id, "target") for window in windows if window.kind in TRANSFORMS}
    return _Simulation(objects, windows, duration, gaps, morph_targets)


def run_twin(ir: AnimationSceneIR) -> TwinReport:
    simulation = _simulate(ir)
    objects, windows, duration, gaps = simulation.objects, simulation.windows, simulation.duration, simulation.gaps
    frame_width, frame_height = _frame(ir)
    half_w, half_h = frame_width / 2, frame_height / 2
    times = sorted({round(min(duration, step * QUANTUM_SECONDS), 4) for step in range(int(duration / QUANTUM_SECONDS) + 2)}
                   | {round(t, 4) for window in windows for t in (window.start, (window.start + window.end) / 2, max(window.start, window.end - 1e-3))})
    if len(times) > MAX_SAMPLES:
        stride = math.ceil(len(times) / MAX_SAMPLES)
        times = times[::stride]

    findings: dict[tuple[str, str, str | None], TwinFinding] = {}

    def report(code: TwinCode, severity: str, time: float, node: str | None, message: str, resolution: str,
               related: str | None = None, bounds: Bounds | None = None) -> None:
        key = (code, node or "", related)
        if key not in findings:
            findings[key] = TwinFinding(code=code, severity=severity, time=round(time, 3), nodeId=node, relatedNodeId=related,
                                        message=message, resolution=resolution, bounds=bounds)

    empty_since: float | None = None
    seen_any = False
    previous_visible: list[tuple[_Object, Bounds]] | None = None
    for time in times:
        visible = [(obj, obj.bounds_at(time)) for obj in objects.values() if obj.visible_at(time)]
        if visible:
            seen_any = True
            if empty_since is not None and time - empty_since > 1.0 and time < duration:
                report("twin.empty_frame", "warning", empty_since, None,
                       f"Nothing is on screen from {empty_since:.2f}s to {time:.2f}s.",
                       "Shorten the pause or keep an object visible between beats.")
            empty_since = None
        elif seen_any and empty_since is None:
            empty_since = time
        # Geometry findings keep the first offending sample. A held frame cannot add
        # one, but its time still matters to the empty-stretch logic above. Include
        # object identity and order so coincident reveals and removals are not skipped.
        if visible == previous_visible:
            continue
        previous_visible = visible
        for obj, (left, bottom, right, top) in visible:
            height = top - bottom
            outside = right < -half_w or left > half_w or top < -half_h or bottom > half_h
            crossing = left < -half_w - EDGE_MARGIN or right > half_w + EDGE_MARGIN or bottom < -half_h - EDGE_MARGIN or top > half_h + EDGE_MARGIN
            if outside:
                report("twin.offscreen", "error", time, obj.node_id, f"{obj.name} is outside the frame at {time:.2f}s.",
                       "Move it inside the frame or widen the camera frame.", bounds=(left, bottom, right, top))
            elif crossing:
                report("twin.clipped", "error" if obj.text else "warning", time, obj.node_id,
                       f"{obj.name} crosses the frame edge at {time:.2f}s.",
                       "Move or shrink it so it stays inside the frame.", bounds=(left, bottom, right, top))
            if obj.text and height < 0.18:
                report("twin.too_small", "warning", time, obj.node_id, f"{obj.name} is likely too small to read.",
                       "Increase its font size.", bounds=(left, bottom, right, top))
        texts = [(obj, bounds) for obj, bounds in visible if obj.text]
        for index, (first, first_bounds) in enumerate(texts):
            for second, second_bounds in texts[index + 1:]:
                shared = _overlap(first_bounds, second_bounds)
                if shared > 0.15 * min(_area(first_bounds), _area(second_bounds)):
                    later, earlier = (second, first) if (second.appear or 0) >= (first.appear or 0) else (first, second)
                    report("twin.overlap", "error", time, later.node_id,
                           f"{later.name} overlaps {earlier.name} at {time:.2f}s.",
                           "Move one label so they no longer overlap.", related=earlier.node_id,
                           bounds=later.bounds_at(time))
            for obj, bounds in visible:
                if obj.text or obj.kind in {"axes", "number_plane"} or obj is first:
                    continue
                if _overlap(first_bounds, bounds) > 0.5 * _area(first_bounds):
                    report("twin.overlap", "warning", time, first.node_id, f"{first.name} sits on top of {obj.name} at {time:.2f}s.",
                           "Move the label beside the object it describes.", related=obj.node_id, bounds=first_bounds)
    for obj in objects.values():
        if obj.appear is None and obj.node_id not in simulation.morph_targets:
            report("twin.never_visible", "warning", 0.0, obj.node_id, f"{obj.name} is never shown.",
                   "Animate it (for example Create or Write) or remove it.")
    ordered = sorted(findings.values(), key=lambda item: (item.severity != "error", item.time, item.code))
    return TwinReport(passed=not any(item.severity == "error" for item in ordered), duration=duration,
                      frameWidth=frame_width, frameHeight=frame_height, samples=len(times), quantum=QUANTUM_SECONDS,
                      estimatedNodes=len(objects), findings=ordered, gaps=gaps)


def auto_fix(scene: GraphRequest, report: TwinReport, *, protected: set[str] | None = None) -> tuple[GraphRequest, list[str]]:
    """Deterministic fixes for positioned blocks: pull clipped/off-screen items inside and separate overlapping labels."""
    nodes = {node.id: node for node in scene.graph.nodes}
    half_w, half_h = report.frame_width / 2 - 0.3, report.frame_height / 2 - 0.3
    updates: dict[str, dict[str, Any]] = {}
    changes: list[str] = []
    for finding in report.findings:
        node = nodes.get(finding.node_id or "")
        if node is None or (protected and node.id in protected) or finding.bounds is None or finding.severity != "error":
            continue
        p = {**node.parameters, **updates.get(node.id, {})}
        if not {"x", "y"} <= set(COMPONENT_BY_ID[node.component_id]["parameters"]):
            continue
        left, bottom, right, top = finding.bounds
        dx = dy = 0.0
        if finding.code in {"twin.offscreen", "twin.clipped"}:
            if right - left < 2 * half_w:
                dx = (-half_w - left) if left < -half_w else (half_w - right) if right > half_w else 0.0
            if top - bottom < 2 * half_h:
                dy = (-half_h - bottom) if bottom < -half_h else (half_h - top) if top > half_h else 0.0
        elif finding.code == "twin.overlap" and finding.related_node_id in nodes:
            height = top - bottom
            dy = -(height + 0.35) if bottom - height - 0.35 > -half_h else height + 0.35
        if dx or dy:
            # Stay within each parameter's declared range, so a fix never makes the block invalid.
            specs = COMPONENT_BY_ID[node.component_id]["parameters"]
            x, y = (_bounded(round(_num(p.get(name)) + delta, 3), specs[name]) for name, delta in (("x", dx), ("y", dy)))
            updates[node.id] = {**updates.get(node.id, {}), "x": x, "y": y}
            changes.append(f"Moved {COMPONENT_BY_ID[node.component_id]['name']} ({node.id}) by ({dx:+.2f}, {dy:+.2f}) for {finding.code}.")
    if not updates:
        return scene, []
    graph_nodes = [GraphNode.model_validate({**node.model_dump(by_alias=True), "parameters": {**node.parameters, **updates[node.id]}})
                   if node.id in updates else node for node in scene.graph.nodes]
    return scene.model_copy(update={"graph": scene.graph.model_copy(update={"nodes": graph_nodes})}), changes


def _bounded(value: float, spec: dict[str, Any]) -> float:
    if spec.get("min") is not None:
        value = max(float(spec["min"]), value)
    if spec.get("max") is not None:
        value = min(float(spec["max"]), value)
    return value


def to_issues(report: TwinReport, scene: GraphRequest) -> list[ValidationIssue]:
    """Error findings on adjustable blocks, as parameter-scoped diagnostics for the targeted model repair."""
    nodes = {node.id: node for node in scene.graph.nodes}
    issues = []
    for finding in report.findings:
        node = nodes.get(finding.node_id or "")
        if finding.severity != "error" or node is None:
            continue
        adjustable = [name for name in ADJUSTABLE if name in COMPONENT_BY_ID[node.component_id]["parameters"]]
        if adjustable:
            issues.append(ValidationIssue(code="parameter.layout", message=finding.message, nodeId=node.id,
                                          parameters=adjustable, resolution=finding.resolution, start=finding.time))
    return issues[:20]
