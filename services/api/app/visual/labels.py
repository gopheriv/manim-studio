"""Match native label observations to decoded video and assess legibility cues."""
from __future__ import annotations

from itertools import combinations
from pathlib import Path

import av
import numpy as np

from ..ir import AnimationSceneIR
from ..registry import COMPONENT_BY_ID
from .contract import NativeLabel, NativeLabelFrame, NativeLabelTrace, VisualFinding


ANNOTATION_KINDS = {
    "text", "formula", "math_terms", "text_arrow_annotation", "text_axis_labels", "text_brace_label",
    "text_bullet_list", "text_callout", "text_caption", "text_code", "text_coordinate_label", "text_decimal_number",
    "text_formula_substitution", "text_integer", "text_legend", "text_line_label", "text_markup",
    "text_matrix_entry_label", "text_math_table", "text_number_line_labels", "text_paragraph",
    "text_point_label", "text_title",
}


def annotation_nodes(ir: AnimationSceneIR) -> list[str]:
    return [node.id for node in ir.nodes if COMPONENT_BY_ID[node.component_id]["kind"] in ANNOTATION_KINDS]


def align_trace(video: Path, trace: NativeLabelTrace, width: int, height: int,
                digest: str) -> dict[float, NativeLabelFrame]:
    if trace.ir_digest != digest or (trace.width, trace.height) != (width, height):
        return {}
    if not trace.frames or trace.frames[0].index != 0 or trace.frames[-1].index != trace.frame_count - 1:
        return {}
    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        if stream.time_base is None or (stream.frames and stream.frames != trace.frame_count):
            return {}
        timestamps = []
        for packet in container.demux(stream):
            if packet.size and packet.pts is not None:
                timestamps.append(packet.pts)
            if len(timestamps) > trace.frame_count:
                return {}
        if len(timestamps) != trace.frame_count or len(set(timestamps)) != trace.frame_count:
            return {}
        timestamps.sort()
        origin = stream.start_time or 0
        aligned = {}
        for frame in trace.frames:
            if frame.index >= len(timestamps):
                return {}
            time = round(float((timestamps[frame.index] - origin) * stream.time_base), 6)
            if time < 0 or time in aligned:
                return {}
            aligned[time] = frame
    return aligned


def _backdrop(pixels: np.ndarray, bounds: tuple[float, float, float, float], width: int, height: int) -> np.ndarray | None:
    sample_height, sample_width = pixels.shape[:2]
    x0, y0, x1, y1 = bounds
    left, right = round(x0 / width * sample_width), round(x1 / width * sample_width)
    top, bottom = round(y0 / height * sample_height), round(y1 / height * sample_height)
    if right <= left or bottom <= top:
        return None
    # Read a ring just outside the glyph envelope. If the backdrop is
    # patterned or mixed, the median would be misleading and we skip it.
    ring = [pixels[max(0, top - 3):top, left:right], pixels[bottom:bottom + 3, left:right],
            pixels[top:bottom, max(0, left - 3):left], pixels[top:bottom, right:right + 3]]
    values = np.concatenate([strip.reshape(-1, 3) for strip in ring], axis=0)
    if len(values) < 12:
        return None
    low, high = np.percentile(values, [10, 90], axis=0)
    if float(np.max(high - low)) > 40:
        return None
    return np.median(values, axis=0) / 255


def _luminance(rgb: np.ndarray) -> float:
    linear = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    return float(linear @ np.array([.2126, .7152, .0722]))


def assess_labels(frame: NativeLabelFrame, pixels: np.ndarray, time: float, width: int,
                  height: int) -> tuple[list[VisualFinding], list[str], list[str], int]:
    findings = []
    visible: list[tuple[NativeLabel, tuple[float, float, float, float]]] = []
    size_checks: list[str] = []
    contrast_checks: list[str] = []
    for label in frame.labels:
        left, top, right, bottom = label.bounds
        clipped = (max(0.0, left), max(0.0, top), min(width, right), min(height, bottom))
        if clipped[2] <= clipped[0] or clipped[3] <= clipped[1]:
            findings.append(VisualFinding(code="visual.offscreen", time=time, nodeId=label.node_id, evidence="native_bounds", boundsPx=label.bounds,
                message=f"Label {label.node_id} is outside the camera view.", resolution="Move the label into the viewport at this time."))
            continue
        visible.append((label, clipped))
        if left < -2 or top < -2 or right > width + 2 or bottom > height + 2:
            findings.append(VisualFinding(code="visual.label_clipping", time=time, nodeId=label.node_id, evidence="native_bounds", boundsPx=label.bounds,
                message=f"Label {label.node_id} extends beyond the frame.", resolution="Move the label or give it more space in the camera view."))
            continue
        if not label.settled:
            continue
        size_checks.append(label.node_id)
        if bottom - top < 12:
            findings.append(VisualFinding(code="visual.label_small", time=time, nodeId=label.node_id, evidence="native_bounds", boundsPx=label.bounds,
                message=f"Label {label.node_id} is {bottom - top:.1f} pixels high in this export.",
                resolution="Increase the label size or inspect it at the intended playback size."))
        if label.paint is None:
            continue
        backdrop = _backdrop(pixels, clipped, width, height)
        if backdrop is None:
            continue
        contrast_checks.append(label.node_id)
        red, green, blue, opacity = label.paint
        foreground = np.array([red, green, blue]) * opacity + backdrop * (1 - opacity)
        low, high = sorted((_luminance(foreground), _luminance(backdrop)))
        ratio = (high + .05) / (low + .05)
        if ratio < 2.5:
            findings.append(VisualFinding(code="visual.label_low_contrast", time=time, nodeId=label.node_id,
                evidence="pixels_and_native_label", boundsPx=label.bounds, contrastRatio=round(ratio, 3),
                backdropColor="#" + "".join(f"{round(channel * 255):02x}" for channel in backdrop),
                message=f"Label {label.node_id} has low estimated contrast against the nearby background ({ratio:.1f}:1).",
                resolution="Choose a more distinct label color or a clearer background behind it."))

    overlap_checks = 0
    for (first, a), (second, b) in combinations(visible, 2):
        if first.node_id == second.node_id:
            continue
        overlap_checks += 1
        x = min(a[2], b[2]) - max(a[0], b[0])
        y = min(a[3], b[3]) - max(a[1], b[1])
        smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
        if x >= 4 and y >= 4 and x * y >= .25 * smaller:
            left, right = sorted((first, second), key=lambda label: label.node_id)
            findings.append(VisualFinding(code="visual.label_overlap", time=time, nodeId=left.node_id, relatedNodeId=right.node_id,
                evidence="native_bounds", boundsPx=left.bounds, relatedBoundsPx=right.bounds,
                message=f"Labels {left.node_id} and {right.node_id} have overlapping bounds.",
                resolution="Separate the labels or stagger their visibility if the overlap is unintended."))
    return findings, size_checks, contrast_checks, overlap_checks
