"""Compare stable native layout across sampled frames and against supported poses."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from ..ir import AnimationSceneIR
from ..registry import COMPONENT_BY_ID
from ..scene_evaluator import evaluate_scene
from ..temporal import event_end
from .contract import NativeLabelFrame, VisualFinding


MAX_LAYOUT_OBJECTS = 32
_PRIMITIVES = {"circle", "dot", "ellipse", "line", "polygon", "rectangle", "square"}
_FRAMING_KINDS = _PRIMITIVES | {"arrow", "vector", "triangle", "arc", "regular_polygon"}
FRAMING_PADDING = 6
Bounds = tuple[float, float, float, float]


def layout_nodes(ir: AnimationSceneIR) -> list[str]:
    if ir.backend.scene_class != "Scene":
        return []
    used = {edge.source.node_id for edge in ir.connections if edge.source.type == "mobject"}
    return [node.id for node in ir.nodes if node.behavior == "object" and node.id in used]


def _visible(bounds: Bounds, width: int, height: int) -> bool:
    left, top, right, bottom = bounds
    return right > 0 and left < width and bottom > 0 and top < height


def viewport_factor(bounds: Bounds, width: int, height: int, padding: int = FRAMING_PADDING) -> float:
    left, top, right, bottom = bounds
    half_width, half_height = width / 2, height / 2
    return max(max(abs(left - half_width), abs(right - half_width)) / (half_width - padding),
               max(abs(top - half_height), abs(bottom - half_height)) / (half_height - padding))


def _dimensions(bounds: Bounds) -> tuple[float, float]:
    return bounds[2] - bounds[0], bounds[3] - bounds[1]


def _scaled(bounds: Bounds, reference: Bounds, pixels: float, fraction: float) -> bool:
    return any(abs(actual - expected) >= max(pixels, expected * fraction)
               for actual, expected in zip(_dimensions(bounds), _dimensions(reference), strict=True))


def _center_distance(first: Bounds, second: Bounds) -> float:
    return math.hypot(first[0] + first[2] - second[0] - second[2],
                      first[1] + first[3] - second[1] - second[3]) / 2


@dataclass
class LayoutAssessment:
    comparisons: int = 0
    expected_poses: int = 0
    findings: list[VisualFinding] = field(default_factory=list)
    framing: dict[str, tuple[float, VisualFinding]] = field(default_factory=dict)
    framing_checks: int = 0


def assess_layout(ir: AnimationSceneIR, frames: dict[float, NativeLabelFrame], width: int, height: int) -> LayoutAssessment:
    result = LayoutAssessment()
    primitives = {node.id for node in ir.nodes if COMPONENT_BY_ID[node.component_id]["kind"] in _PRIMITIVES}
    framing_nodes = {node.id for node in ir.nodes if COMPONENT_BY_ID[node.component_id]["kind"] in _FRAMING_KINDS}
    writes: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for event in ir.events:
        for resource in event.write_set:
            writes[resource.node_id].append((event.start, float(event_end(event))))
    reference: dict[str, tuple[int, float, float, Bounds]] = {}

    for time, frame in sorted(frames.items()):
        if frame.scene_time is None or not frame.objects:
            continue
        for item in frame.objects:
            bounds = item.bounds
            if bounds is not None and item.node_id in framing_nodes:
                result.framing_checks += 1
                if viewport_factor(bounds, width, height, padding=-2) > 1:
                    factor = viewport_factor(bounds, width, height)
                    if item.node_id not in result.framing or factor > result.framing[item.node_id][0]:
                        result.framing[item.node_id] = (factor, VisualFinding(
                            code="visual.object_framing", time=time, nodeId=item.node_id, evidence="native_layout", boundsPx=bounds,
                            message=f"The measured bounds of {item.node_id} extend outside the camera frame.",
                            resolution="Inspect the framing at this time or review a wider camera frame."))
            baseline = reference.get(item.node_id)
            if baseline:
                epoch, previous_time, scene_time, previous_bounds = baseline
                authored_change = any(start < frame.scene_time - 1e-7 and end > scene_time + 1e-7
                                      for start, end in writes[item.node_id])
                if epoch != item.epoch or authored_change:
                    reference.pop(item.node_id)
                    baseline = None
            if baseline:
                result.comparisons += 1
                common = dict(time=time, nodeId=item.node_id, evidence="native_layout", boundsPx=bounds,
                              referenceTime=previous_time, referenceBoundsPx=previous_bounds)
                if bounds is None:
                    result.findings.append(VisualFinding(code="visual.object_missing", **common,
                        message=f"Block {item.node_id} disappeared during an interval with no scheduled change to it.",
                        resolution="Inspect this frame and the earlier sample for visibility or object lifecycle changes."))
                    continue
                distance = _center_distance(bounds, previous_bounds)
                if distance >= max(3, min(width, height) * .01):
                    result.findings.append(VisualFinding(code="visual.layout_shift", **common,
                        message=f"Block {item.node_id} moved {distance:.1f} pixels during an interval with no scheduled change to it.",
                        resolution="Inspect the bounds at both samples and check the block's position or animation targets."))
                if _scaled(bounds, previous_bounds, 3, .10):
                    result.findings.append(VisualFinding(code="visual.unexpected_scale", **common,
                        message=f"Block {item.node_id} changed projected size during an interval with no scheduled change to it.",
                        resolution="Inspect the bounds at both samples and check the block's scale and transforms."))
            elif bounds is not None and _visible(bounds, width, height):
                reference[item.node_id] = (item.epoch, time, frame.scene_time, bounds)

        measured = {item.node_id: item.bounds for item in frame.objects if item.node_id in primitives}
        if not measured:
            continue
        expected = evaluate_scene(ir, frame.scene_time)
        if not expected.supported:
            continue
        scale = width / expected.frame_width
        for obj in expected.objects:
            if obj.node_id not in measured or not obj.visible or max(obj.fill_opacity, obj.stroke_opacity) < .65:
                continue
            left, bottom, right, top = obj.bounds
            projected = (round(width / 2 + left * scale, 3), round(height / 2 - top * scale, 3),
                         round(width / 2 + right * scale, 3), round(height / 2 - bottom * scale, 3))
            if not _visible(projected, width, height) or max(_dimensions(projected)) < 6:
                continue
            result.expected_poses += 1
            bounds = measured[obj.node_id]
            common = dict(time=time, nodeId=obj.node_id, evidence="native_layout_and_estimate", boundsPx=bounds,
                          referenceBoundsPx=projected)
            if bounds is None:
                result.findings.append(VisualFinding(code="visual.object_missing", **common,
                    message=f"Block {obj.node_id} was expected in view but had no visible native geometry.",
                    resolution="Check the block's reveal, opacity, and animation target at this time."))
                continue
            if _center_distance(bounds, projected) >= max(5, min(width, height) * .02):
                result.findings.append(VisualFinding(code="visual.layout_shift", **common,
                    message=f"Block {obj.node_id} differs in projected position from its expected geometry.",
                    resolution="Compare the native and expected bounds and check the block's position and transforms."))
            if _scaled(bounds, projected, 4, .20):
                result.findings.append(VisualFinding(code="visual.unexpected_scale", **common,
                    message=f"Block {obj.node_id} differs in projected size from its expected geometry.",
                    resolution="Compare the native and expected bounds and check the block's dimensions and scale."))
    return result
