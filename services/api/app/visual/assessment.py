"""Inspect decoded frames and corroborate viewport estimates when supported."""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from ..ir import AnimationSceneIR, IREvent
from ..render_identity import VideoVerification
from ..scene_evaluator import evaluate_scene
from ..temporal import event_end
from .contract import FrameSample, FrameSide, NativeLabelFrame, NativeLabelTrace, VisualCheck, VisualFinding, VisualReport
from .labels import align_trace, annotation_nodes, assess_labels
from .layout import assess_layout, layout_nodes, viewport_factor

MAX_SAMPLES = 12
MAX_FINDINGS = 24
MAX_SAMPLE_DIMENSION = 384
SIDES: tuple[FrameSide, ...] = ("left", "right", "top", "bottom")


@dataclass(frozen=True)
class SampleRequest:
    time: float
    reasons: tuple[str, ...]


def sample_plan(events: tuple[IREvent, ...], duration: float, fps: float) -> list[SampleRequest]:
    requests: dict[float, set[str]] = defaultdict(set)

    def add(time: float, reason: str) -> None:
        requests[round(max(0.0, min(duration, time)), 6)].add(reason)

    add(0, "scene_start")
    add(duration, "scene_end")
    boundaries = set()
    for event in events:
        end = float(event_end(event))
        boundaries.update((event.start, end))
        add(event.start, "event_start")
        add(end - min(1 / fps, event.duration / 4), "before_event_end")
        add(end, "event_end")
        add(event.start + event.duration / 2, "event_midpoint")

    active = 0
    changes: dict[float, int] = defaultdict(int)
    for event in events:
        changes[event.start] += 1
        changes[float(event_end(event))] -= 1
    ordered_boundaries = sorted(boundaries)
    for left, right in zip(ordered_boundaries, ordered_boundaries[1:]):
        active += changes[left]
        if active > 1:
            add((left + right) / 2, "event_overlap")
    for fraction in (.25, .5, .75):
        add(duration * fraction, "time_coverage")

    chosen = {time for time, reasons in requests.items() if {"scene_start", "scene_end"} & reasons}

    def choose(candidates: list[float], count: int) -> None:
        candidates = [time for time in candidates if time not in chosen]
        count = min(count, len(candidates), MAX_SAMPLES - len(chosen))
        for index in range(count):
            chosen.add(candidates[min(len(candidates) - 1, (2 * index + 1) * len(candidates) // (2 * count))])

    times = sorted(requests)
    choose([time for time in times if "event_overlap" in requests[time]], 3)
    choose([time for time in times if {"event_start", "before_event_end", "event_end"} & requests[time]], 4)
    choose([time for time in times if "event_midpoint" in requests[time]], 3)
    choose(times, MAX_SAMPLES)
    return [SampleRequest(time, tuple(sorted(requests[time]))) for time in sorted(chosen)]


def _read_sample(container, stream, request: SampleRequest, fps: float,
                 max_dimension: int = MAX_SAMPLE_DIMENSION) -> tuple[float, np.ndarray]:
    time_base = stream.time_base
    if time_base is None:
        raise ValueError("Video has no stream time base.")
    origin = stream.start_time or 0
    # Seeking slightly before the end finds the final GOP even when the
    # container duration extends beyond the last presentation timestamp.
    offset = max(0, request.time - (2 / fps if "scene_end" in request.reasons else 0))
    container.seek(origin + int(offset / time_base), stream=stream, backward=True)
    chosen = None
    time = 0.0
    for frame in container.decode(stream):
        if frame.pts is None:
            continue
        chosen = frame
        time = float(frame.pts * (frame.time_base or time_base) - origin * time_base)
        if "scene_end" not in request.reasons and time + 1e-6 >= request.time:
            break
    if chosen is None:
        raise ValueError("No timestamped video frame could be sampled.")
    scale = min(1.0, max_dimension / max(chosen.width, chosen.height))
    pixels = chosen.reformat(width=max(1, round(chosen.width * scale)),
                             height=max(1, round(chosen.height * scale)), format="rgb24").to_ndarray()
    return max(0.0, time), pixels


def _rgb(color: str) -> np.ndarray:
    return np.array([int(color[index:index + 2], 16) for index in (1, 3, 5)], dtype=np.int16)


def _foreground(pixels: np.ndarray, background: np.ndarray) -> tuple[float, list[FrameSide]]:
    mask = np.max(np.abs(pixels.astype(np.int16) - background), axis=2) > 24
    fraction = float(np.mean(mask))
    if fraction > .98:
        # A filled viewport gives no useful evidence of a cropped border.
        return fraction, []
    border = (mask[:, :2].any(axis=1), mask[:, -2:].any(axis=1),
              mask[:2, :].any(axis=0), mask[-2:, :].any(axis=0))
    sides = [side for side, band in zip(SIDES, border, strict=True)
             if np.count_nonzero(band) >= max(3, math.ceil(.015 * band.size))]
    return fraction, sides


def _geometry_findings(ir: AnimationSceneIR, sample: FrameSample, background: np.ndarray,
                       width: int, height: int) -> tuple[bool, bool, list[VisualFinding]]:
    state = evaluate_scene(ir, sample.time)
    if not state.supported:
        return False, False, []
    # Cairo keeps the configured width and derives the world height from the
    # encoded aspect ratio. This matters on nonstandard render profiles.
    half_width = state.frame_width / 2
    half_height = half_width * height / width
    margin = half_width * .025
    expected_in_frame = False
    findings = []
    for obj in state.objects:
        if not obj.visible or max(obj.fill_opacity, obj.stroke_opacity) < .65:
            continue
        left, bottom, right, top = obj.bounds
        outside = (right < -half_width - margin or left > half_width + margin
                   or top < -half_height - margin or bottom > half_height + margin)
        overflows = (left < -half_width - margin, right > half_width + margin,
                     top > half_height + margin, bottom < -half_height - margin)
        if outside:
            findings.append(VisualFinding(code="visual.offscreen", time=sample.time, nodeId=obj.node_id,
                evidence="estimated_geometry", message=f"Block {obj.node_id} is estimated to be outside the camera view.",
                resolution="Check the block's position or motion at this time and adjust the framing if needed."))
        elif any(overflow and side in sample.edges for side, overflow in zip(SIDES, overflows, strict=True)):
            findings.append(VisualFinding(code="visual.possible_clipping", time=sample.time, nodeId=obj.node_id,
                evidence="pixels_and_estimate", message=f"Block {obj.node_id} may be clipped where content reaches the frame edge.",
                resolution="Inspect the frame and leave more space around the object if the crop is unintended."))
        elif not any(overflows):
            if max(right - left, top - bottom) >= 2 * half_width * .025 and np.max(np.abs(_rgb(obj.color) - background)) >= 48:
                expected_in_frame = True
                if sample.foreground_fraction < .00035:
                    findings.append(VisualFinding(code="visual.unexpected_blank", time=sample.time, nodeId=obj.node_id,
                        evidence="pixels_and_estimate", message=f"The frame is nearly background-only where {obj.node_id} is expected to be visible.",
                        resolution="Check the object's reveal, opacity, and color at this time."))
    return True, expected_in_frame, findings


def assess_video(path: Path, ir: AnimationSceneIR, verification: VideoVerification, background_color: str,
                 native_trace: NativeLabelTrace | None = None) -> VisualReport:
    background = _rgb(background_color)
    fps = float(Fraction(verification.frame_rate))
    digest = ir.digest()
    expected_labels = set(annotation_nodes(ir))
    expected_layout = set(layout_nodes(ir))
    native = {}
    if native_trace is not None and all(
        all(label.node_id in expected_labels for label in frame.labels)
        and all(item.node_id in expected_layout for item in frame.objects) for frame in native_trace.frames
    ):
        try:
            native = align_trace(path, native_trace, verification.width, verification.height, digest)
        except (OSError, ValueError, av.FFmpegError):
            pass
    plan = ([SampleRequest(time, tuple(frame.reasons)) for time, frame in native.items()]
            if native else sample_plan(ir.events, verification.duration, fps))
    samples: dict[float, FrameSample] = {}
    matched: dict[float, NativeLabelFrame] = {}
    label_observations: list[VisualFinding] = []
    native_frames = visible_labels = size_checks = contrast_checks = overlap_checks = 0
    failed = 0
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        for request in plan:
            try:
                time, pixels = _read_sample(container, stream, request, fps)
            except (ValueError, av.FFmpegError):
                failed += 1
                continue
            time = round(time, 6)
            previous = samples.get(time)
            if previous is not None:
                previous.reasons = sorted(set(previous.reasons) | set(request.reasons))
                continue
            fraction, sides = _foreground(pixels, background)
            native_frame = native.get(time) if abs(time - request.time) < 1e-6 else None
            samples[time] = FrameSample(requestedTime=native_frame.requested_time if native_frame else request.time,
                                        time=time, reasons=list(request.reasons), foregroundFraction=round(fraction, 6),
                                        edges=sides, nativeLabelCount=len(native_frame.labels) if native_frame else None)
            if native_frame is not None:
                matched[time] = native_frame
                observations, sizes, contrasts, overlaps = assess_labels(native_frame, pixels, time, verification.width, verification.height)
                sample = samples[time]
                sample.native_label_ids = sorted({label.node_id for label in native_frame.labels})
                sample.label_size_ids = sorted(set(sizes))
                sample.label_contrast_ids = sorted(set(contrasts))
                sample.layout_object_ids = sorted({item.node_id for item in native_frame.objects})
                sample.measured_object_ids = sorted({item.node_id for item in native_frame.objects if item.bounds is not None})
                sample.framed_object_ids = sorted({item.node_id for item in native_frame.objects
                    if item.bounds is not None and viewport_factor(item.bounds, verification.width, verification.height, padding=0) <= 1})
                boxes: dict[str, tuple[float, float, float, float]] = {}
                for node_id, bounds in [*((label.node_id, label.bounds) for label in native_frame.labels),
                                        *((item.node_id, item.bounds) for item in native_frame.objects if item.bounds is not None)]:
                    known = boxes.get(node_id, bounds)
                    boxes[node_id] = (min(known[0], bounds[0]), min(known[1], bounds[1]),
                                      max(known[2], bounds[2]), max(known[3], bounds[3]))
                sample.object_bounds = {node_id: tuple(round(float(value), 1) for value in box)
                                        for node_id, box in sorted(boxes.items())}
                label_observations.extend(observations)
                native_frames += 1
                visible_labels += len(native_frame.labels)
                size_checks += len(sizes)
                contrast_checks += len(contrasts)
                overlap_checks += overlaps
    if not samples:
        return VisualReport.not_run("No timestamped frames could be sampled from the verified MP4.", digest)

    findings: dict[tuple[str, str | None, str | None], VisualFinding] = {}
    estimated_frames = 0
    expected_frames = 0
    first_edge = next((sample for sample in samples.values() if sample.edges), None)
    if first_edge:
        findings[("visual.frame_edge", None, None)] = VisualFinding(code="visual.frame_edge", time=first_edge.time, evidence="pixels",
            message=f"Foreground pixels reach the {' and '.join(first_edge.edges)} edge of the frame.",
            resolution="Inspect the framing at this time if the content should stay inside the viewport.")
    for item in label_observations:
        findings.setdefault((item.code, item.node_id, item.related_node_id), item)
    layout = assess_layout(ir, matched, verification.width, verification.height)
    for _, item in layout.framing.values():
        findings.setdefault((item.code, item.node_id, item.related_node_id), item)
    for item in layout.findings:
        findings.setdefault((item.code, item.node_id, item.related_node_id), item)
    geometry_codes = set()
    for sample in samples.values():
        supported, expected, observed = _geometry_findings(ir, sample, background, verification.width, verification.height)
        estimated_frames += int(supported)
        expected_frames += int(expected)
        for item in observed:
            geometry_codes.add(item.code)
            findings.setdefault((item.code, item.node_id, item.related_node_id), item)

    layout_partial = bool(expected_layout and (not matched or failed or len(matched) != len(samples)
                                               or (native_trace and native_trace.layout_truncated)))
    checks = [
        VisualCheck(name="sampled_frames", status="incomplete" if failed else "checked",
                    detail=f"Decoded {len(samples)} distinct frames. {failed} requested samples could not be decoded."),
        VisualCheck(name="frame_edges", status="findings" if first_edge else "incomplete" if failed else "checked",
                    detail="Checked decoded pixels against the authored background near each frame edge."),
        VisualCheck(name="estimated_bounds", status="findings" if geometry_codes & {"visual.offscreen", "visual.possible_clipping"}
                    else "checked" if estimated_frames == len(samples) and not failed else "incomplete" if estimated_frames else "not_run",
                    detail=f"Estimated object bounds for {estimated_frames} of {len(samples)} sampled frames. Unsupported scenes need native geometry evidence."),
        VisualCheck(name="expected_foreground", status="findings" if "visual.unexpected_blank" in geometry_codes
                    else "checked" if expected_frames and estimated_frames == len(samples) and not failed
                    else "incomplete" if expected_frames else "not_run",
                    detail=f"Checked {expected_frames} sampled frames with sufficiently visible, contrasting estimated geometry."),
        VisualCheck(name="layout_stability",
                    status="findings" if any(item.evidence == "native_layout" for item in layout.findings)
                    else "incomplete" if layout_partial else "checked" if layout.comparisons else "not_run",
                    detail=f"Compared {layout.comparisons} stable object pairs across matched frames. Animated objects and updaters are excluded."),
        VisualCheck(name="expected_object_geometry",
                    status="findings" if any(item.evidence == "native_layout_and_estimate" for item in layout.findings)
                    else "incomplete" if layout_partial else "checked" if layout.expected_poses else "not_run",
                    detail=f"Checked {layout.expected_poses} expected in-view primitive poses against native presence, position, and size."),
        VisualCheck(name="native_object_framing",
                    status="findings" if layout.framing else "incomplete" if layout_partial else "checked" if layout.framing_checks else "not_run",
                    detail=f"Checked viewport containment for {layout.framing_checks} stable geometry observations."),
        VisualCheck(name="vision", status="not_run", detail="No vision model was called."),
    ]
    native_partial = bool(native_trace and native_trace.truncated) or native_frames != len(samples) or bool(failed)
    label_codes = {item.code for item in label_observations}
    if expected_labels and native_frames:
        for name, tested, found, detail in (
            ("native_label_bounds", visible_labels, bool(label_codes & {"visual.label_clipping", "visual.offscreen"}),
             f"Observed {visible_labels} visible label bounds in {native_frames} matched frames."),
            ("label_size", size_checks, "visual.label_small" in label_codes,
             f"Checked pixel height for {size_checks} settled label observations."),
            ("label_contrast", contrast_checks, "visual.label_low_contrast" in label_codes,
             f"Compared {contrast_checks} settled, single-color labels against nearby decoded pixels."),
            ("label_overlap", overlap_checks, "visual.label_overlap" in label_codes,
             f"Compared {overlap_checks} visible label pairs from different blocks."),
        ):
            checks.append(VisualCheck(name=name, status="findings" if found else "not_run" if not tested
                                      else "incomplete" if native_partial else "checked", detail=detail))
    else:
        if not expected_labels:
            detail = "No supported annotation blocks were present."
        elif ir.backend.scene_class != "Scene":
            detail = "Native label checks support 2D Cairo scenes."
        else:
            detail = "Native label observations could not be matched to decoded frames."
        checks.append(VisualCheck(name="native_labels", status="not_run", detail=detail))
    partial = failed or estimated_frames != len(samples) or (expected_labels and native_partial) or layout_partial
    return VisualReport(status="findings" if findings else "partial" if partial else "complete",
                        irDigest=digest, samples=sorted(samples.values(), key=lambda item: item.time),
                        findings=list(findings.values())[:MAX_FINDINGS], checks=checks,
                        omittedFindings=max(0, len(findings) - MAX_FINDINGS))


def main() -> None:
    payload = json.load(sys.stdin)
    ir = AnimationSceneIR.model_validate_json(Path(sys.argv[2]).read_bytes())
    if ir.digest() != payload["irDigest"]:
        raise ValueError("The visual assessment IR differs from the render identity.")
    verification = VideoVerification.model_validate(payload["verification"])
    video = Path(sys.argv[1])
    trace_path = video.with_name("native-labels.json")
    trace = None
    try:
        if trace_path.is_file() and trace_path.stat().st_size <= 1_000_000:
            trace = NativeLabelTrace.model_validate_json(trace_path.read_bytes())
    except (OSError, ValueError):
        pass
    report = assess_video(video, ir, verification, payload["background"], trace)
    print(report.model_dump_json(by_alias=True))


if __name__ == "__main__":
    main()
