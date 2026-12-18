"""Manim 0.21 entry point with encoding status and bounded Cairo geometry observations."""
from __future__ import annotations

import inspect
import json
import os
import sys
from pathlib import Path

import numpy as np
from manim import AnimationGroup, DecimalNumber, MarkupText, MathTex, Paragraph, Text, VMobject, Wait, __version__
from manim.__main__ import main as manim_cli
from manim.renderer.cairo_renderer import CairoRenderer

LABEL_TYPES = (DecimalNumber, MarkupText, MathTex, Paragraph, Text)
MAX_LABELS = 64
MAX_LAYOUT_POINTS = 16_384
# Bytes of rendered frames that may wait for the encoder. ManimCE 0.21 queues frames for its serial encoder without a
# limit, so a scene that draws faster than libx264 encodes holds most of its frames in memory at once: 240 frames of
# 1080p RGBA are 2 GiB, the render sandbox's whole memory limit. With a bound the renderer waits for the encoder.
FRAME_QUEUE_BYTES = 64 * 1024 ** 2


def bound_frame_queue() -> None:
    """Give ManimCE 0.21's serial partial-movie encoder a bounded frame queue (about 8 frames at 1080p)."""
    from manim import config
    from manim.scene import scene_file_writer

    job = scene_file_writer._PartialMovieEncodeJob
    start = job.__init__

    def bounded(self, *args, frame_queue_size: int, **kwargs) -> None:
        if frame_queue_size == 0:  # Queue's "unbounded"; parallel encoding passes its own bound.
            frame_bytes = max(1, config.pixel_width * config.pixel_height * 4)
            frame_queue_size = max(2, FRAME_QUEUE_BYTES // frame_bytes)
        start(self, *args, frame_queue_size=frame_queue_size, **kwargs)

    job.__init__ = bounded


def label_roots(mobject):
    if isinstance(mobject, LABEL_TYPES):
        yield mobject
    else:
        for child in mobject.submobjects:
            yield from label_roots(child)


def animated_members(animations) -> set[int]:
    members = set()
    for animation in animations:
        if isinstance(animation, Wait):
            continue
        members.update(id(item) for item in animation.mobject.get_family())
        target = getattr(animation, "target_mobject", None)
        if target is not None:
            members.update(id(item) for item in target.get_family())
        if isinstance(animation, AnimationGroup):
            members.update(animated_members(animation.animations))
    return members


def layout_bounds(family, visible: set[int], camera):
    """Return whether the observation is usable and the visible vector bounds."""
    vectors = [item for item in family if isinstance(item, VMobject)]
    if (not vectors or any(not isinstance(item, VMobject) and len(item.points) for item in family)
            or sum(len(item.points) for item in vectors) > MAX_LAYOUT_POINTS):
        return False, None
    low, high = np.full(2, np.inf), np.full(2, -np.inf)
    for item in vectors:
        if id(item) not in visible or not len(item.points):
            continue
        opacity = max(float(item.get_fill_opacity()), float(item.get_stroke_opacity()) if item.get_stroke_width() > 0 else 0)
        if opacity < .55:
            continue
        coords = camera.points_to_subpixel_coords(item, item.points)[:, :2]
        if not np.isfinite(coords).all():
            return False, None
        low = np.minimum(low, coords.min(axis=0))
        high = np.maximum(high, coords.max(axis=0))
    return True, [round(float(value), 3) for value in (*low, *high)] if np.isfinite(low).all() else None


class Recorder:
    def __init__(self, plan: dict) -> None:
        self.plan = plan
        self.references = None
        self.scene = None
        self.count = 0
        self.dimensions = (0, 0)
        self.truncated = bool(plan["truncated"])
        self.layout_truncated = bool(plan.get("layoutTruncated"))
        self.layout_roots = []
        self.epochs: dict[str, int] = {}
        self.motion = None
        self.scene_offset = 0.0
        self.samples: dict[int, dict] = {}
        self.targets = iter(plan["targets"])
        self.next_target = next(self.targets, None)
        self.last = None
        self.failed = False

    def bind(self, scene) -> None:
        construct = scene.construct.__func__.__code__
        frame = inspect.currentframe()
        try:
            while frame is not None and frame.f_code is not construct:
                frame = frame.f_back
            if frame is None:
                raise ValueError("No generated scene frame for label capture.")
            self.references = [(node_id, frame.f_locals[variable]) for node_id, variable in self.plan["variables"].items()]
            self.layout_roots = [(node_id, frame.f_locals.get(variable))
                                 for node_id, variable in self.plan.get("layoutVariables", {}).items()]
            self.epochs = {node_id: 0 for node_id, _ in self.layout_roots}
        finally:
            del frame

    def labels(self, camera, visible: set[int], moving: set[int]) -> list[dict]:
        labels = []
        for node_id, root in self.references:
            for label in label_roots(root):
                points = []
                paints = set()
                for glyph in label.family_members_with_points():
                    if id(glyph) not in visible:
                        continue
                    fill = float(glyph.get_fill_opacity())
                    stroke = float(glyph.get_stroke_opacity()) if glyph.get_stroke_width() > 0 else 0
                    opacity = max(fill, stroke)
                    if opacity < .55:
                        continue
                    coords = camera.points_to_subpixel_coords(glyph, glyph.points)[:, :2]
                    if not np.isfinite(coords).all():
                        continue
                    points.append(coords)
                    color = glyph.get_fill_color() if fill >= stroke else glyph.get_stroke_color()
                    paints.add(tuple(round(float(value), 3) for value in (*color.to_rgb(), opacity)))
                if not points:
                    continue
                pixels = np.concatenate(points, axis=0)
                bounds = np.concatenate((pixels.min(axis=0), pixels.max(axis=0)))
                labels.append({"nodeId": node_id, "bounds": [round(float(value), 3) for value in bounds],
                               "paint": next(iter(paints)) if len(paints) == 1 else None,
                               "settled": not moving.intersection(id(item) for item in label.get_family())
                               and not label.get_family_updaters()})
                if len(labels) == MAX_LABELS:
                    self.truncated = True
                    return labels
        return labels

    def layout(self, camera, visible: set[int]) -> list[dict]:
        observations = []
        for node_id, root in self.layout_roots:
            if node_id in self.motion:
                continue
            usable, bounds = layout_bounds(root.get_family(), visible, camera) if root is not None else (True, None)
            if usable:
                observations.append({"nodeId": node_id, "bounds": bounds, "epoch": self.epochs[node_id]})
            else:
                self.layout_truncated = True
        return observations

    def record(self, renderer, num_frames: int) -> None:
        if self.failed or self.scene is None or renderer.skip_animations or num_frames <= 0:
            return
        first, end = self.count, self.count + num_frames
        self.count = end
        camera = renderer.camera
        self.dimensions = (camera.pixel_width, camera.pixel_height)
        if self.motion is None:
            self.moving = animated_members(self.scene.animations or ())
            # A parent updater can move a child that has no updater of its own.
            driven = self.moving | {id(member) for item in self.scene.get_mobject_family_members()
                                    if item.get_updaters() for member in item.get_family()}
            self.motion = {node_id for node_id, root in self.layout_roots if self.scene.updaters
                           or (root is not None and (root.get_family_updaters()
                               or driven.intersection(id(item) for item in root.get_family())))}
            for node_id in self.motion:
                self.epochs[node_id] += 1
        requested = []
        while self.next_target is not None and self.next_target["index"] < end:
            if self.next_target["index"] >= first:
                requested.append(self.next_target)
            self.next_target = next(self.targets, None)
        frozen = self.scene.is_current_animation_frozen_frame()
        near_end = frozen or self.scene.last_t + 1.01 / camera.frame_rate >= self.scene.duration
        if not (requested or near_end):
            return
        visible = {id(item) for item in self.scene.get_mobject_family_members()}
        observation = {"labels": self.labels(camera, visible, self.moving), "objects": self.layout(camera, visible)}
        for target in requested:
            elapsed = (target["index"] - first) / camera.frame_rate if frozen else self.scene.last_t
            self.samples[target["index"]] = {**target, **observation, "sceneTime": round(self.scene_offset + elapsed, 8)}
        if near_end:
            elapsed = (num_frames - 1) / camera.frame_rate if frozen else self.scene.last_t
            self.last = {"index": end - 1, "requestedTime": self.plan["duration"],
                         "reasons": ["scene_end"], **observation, "sceneTime": round(self.scene_offset + elapsed, 8)}

    def save(self, path: Path) -> None:
        if self.failed or self.references is None or self.last is None or self.last["index"] != self.count - 1:
            return
        previous = self.samples.get(self.last["index"])
        if previous is not None:
            previous["reasons"] = sorted(set(previous["reasons"]) | {"scene_end"})
        else:
            self.samples[self.last["index"]] = self.last
        width, height = self.dimensions
        payload = {"irDigest": self.plan["irDigest"], "frameCount": self.count, "width": width, "height": height,
                   "truncated": self.truncated, "layoutTruncated": self.layout_truncated,
                   "frames": [self.samples[index] for index in sorted(self.samples)]}
        path.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")


def render(*, section_source_hash: str | None = None) -> None:
    encoding_marker, plan_path, *manim_args = sys.argv[1:]
    if __version__ != "0.21.0":
        manim_cli(args=manim_args, prog_name="manim")
        return

    # This marker is never emitted by exports, generic previews or sandboxed jobs.
    if not plan_path and Path(encoding_marker).name == "preview-sections-encoding.started":
        import runpy

        install = runpy.run_path(str(Path(__file__).with_name("section_preview_capture.py")))["install"]
        expected = section_source_hash or os.environ.get("MANIM_STUDIO_VERIFIED_PREVIEW_SOURCE")
        install(Path(encoding_marker).parent, Path(manim_args[-2]), expected)
    bound_frame_queue()
    from manim.scene.scene_file_writer import SceneFileWriter

    finish = SceneFileWriter.finish

    def mark_encoding(writer):
        try:
            Path(encoding_marker).touch()
        except OSError:
            print("Could not record the final encoding stage.", file=sys.stderr)
        return finish(writer)

    SceneFileWriter.finish = mark_encoding
    if not plan_path:
        manim_cli(args=manim_args, prog_name="manim")
        return
    try:
        plan = json.loads(Path(plan_path).read_bytes())
    except (OSError, ValueError):
        manim_cli(args=manim_args, prog_name="manim")
        return
    recorder = Recorder(plan)
    play = CairoRenderer.play
    add_frame = CairoRenderer.add_frame

    def with_scene(renderer, scene, *args, **kwargs):
        recorder.scene = scene
        recorder.motion = None
        if not recorder.failed and recorder.references is None:
            try:
                recorder.bind(scene)
            except Exception as error:
                recorder.failed = True
                print(f"Label capture unavailable ({type(error).__name__}).", file=sys.stderr)
        try:
            return play(renderer, scene, *args, **kwargs)
        finally:
            recorder.scene_offset += getattr(scene, "duration", 0) or 0
            recorder.scene = None

    def with_capture(renderer, frame, num_frames=1):
        try:
            recorder.record(renderer, num_frames)
        except Exception as error:
            recorder.failed = True
            print(f"Label capture unavailable ({type(error).__name__}).", file=sys.stderr)
        return add_frame(renderer, frame, num_frames)

    CairoRenderer.play = with_scene
    CairoRenderer.add_frame = with_capture
    try:
        manim_cli(args=manim_args, prog_name="manim")
    finally:
        try:
            recorder.save(Path(plan_path).with_name("native-labels.json"))
        except (OSError, ValueError) as error:
            print(f"Label capture could not be saved ({type(error).__name__}).", file=sys.stderr)


if __name__ == "__main__":
    render()
