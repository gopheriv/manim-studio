"""Manim 0.21 entry point with progress, reuse of earlier drafts' animations and bounded Cairo geometry observations."""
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

if __package__:
    from . import formula_typesetter, native_failure, native_frames, native_opengl, native_progress
else:  # Started as a script: this folder is on the import path, the package is not.
    import formula_typesetter
    import native_failure
    import native_frames
    import native_opengl
    import native_progress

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
        self.first = 0  # Frames before the current animation.
        self.frames: native_frames.Frames | None = None  # Knows how many frames the current animation has.
        self.taken: dict[int, dict] = {}  # What was measured during it, by frame within the animation.
        self.ending: dict | None = None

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

    def begin(self, scene) -> None:
        self.scene, self.motion = scene, None
        self.first, self.taken, self.ending = self.count, {}, None

    def _requested(self, end: int) -> list[dict]:
        """The sampling targets before frame ``end`` that this animation covers."""
        requested = []
        while self.next_target is not None and self.next_target["index"] < end:
            if self.next_target["index"] >= self.count:
                requested.append(self.next_target)
            self.next_target = next(self.targets, None)
        return requested

    def _keep(self, target: dict, observation: dict, elapsed: float) -> None:
        self.samples[target["index"]] = {**target, **observation, "sceneTime": round(self.scene_offset + elapsed, 8)}

    def _keep_last(self, observation: dict, elapsed: float, end: int) -> None:
        self.last = {"index": end - 1, "requestedTime": self.plan["duration"],
                     "reasons": ["scene_end"], **observation, "sceneTime": round(self.scene_offset + elapsed, 8)}

    def measurements(self) -> dict | None:
        """What a later draft needs to reuse this animation without drawing it."""
        if self.failed or self.ending is None or self.motion is None:
            return None
        return {"frames": self.count - self.first, "dimensions": list(self.dimensions), "motion": sorted(self.motion),
                "nodes": sorted({node_id for node_id, _ in (*self.references, *self.layout_roots)}),
                "truncated": self.truncated, "layoutTruncated": self.layout_truncated,
                "samples": {str(index): value for index, value in self.taken.items()}, "ending": self.ending}

    def can_replay(self, stored: dict | None) -> bool:
        """Whether the stored measurements answer every question this scene's plan asks about the animation."""
        if stored is None or self.failed or self.references is None or self.scene is None:
            return False
        known, frames = set(stored["nodes"]), stored["frames"]
        shown = ({id(item) for item in self.scene.get_mobject_family_members()}
                 | animated_members(self.scene.animations or ()))
        for node_id, root in (*self.references, *self.layout_roots):
            # A block added to the lesson since then is fine as long as it is not on screen here.
            if node_id not in known and root is not None and shown.intersection(id(item) for item in root.get_family()):
                return False
        return all(str(target["index"] - self.count) in stored["samples"] for target in self.plan["targets"]
                   if self.count <= target["index"] < self.count + frames)

    def replay(self, stored: dict) -> None:
        end = self.count + stored["frames"]
        self.dimensions = tuple(stored["dimensions"])
        self.truncated |= stored["truncated"]
        self.layout_truncated |= stored["layoutTruncated"]
        self.motion = set(stored["motion"]) & self.epochs.keys()
        for node_id in self.motion:
            self.epochs[node_id] += 1
        roots, labelled = dict(self.layout_roots), {node_id for node_id, _ in self.references}
        measured = set(stored["nodes"])

        def current(taken: dict) -> dict:
            objects = [{**item, "epoch": self.epochs[item["nodeId"]]} for item in taken["objects"]
                       if item["nodeId"] in roots]
            for node_id, root in roots.items():
                if node_id not in measured:
                    usable, bounds = layout_bounds(root.get_family(), set(), None) if root is not None else (True, None)
                    if usable:
                        objects.append({"nodeId": node_id, "bounds": bounds, "epoch": self.epochs[node_id]})
            order = {node_id: index for index, node_id in enumerate(roots)}
            return {"labels": [item for item in taken["labels"] if item["nodeId"] in labelled],
                    "objects": sorted(objects, key=lambda item: order[item["nodeId"]])}

        for target in self._requested(end):
            taken = stored["samples"][str(target["index"] - self.count)]
            self._keep(target, current(taken), taken["elapsed"])
        self._keep_last(current(stored["ending"]), stored["ending"]["elapsed"], end)
        self.count = end

    def record(self, renderer, num_frames: int) -> None:
        if self.failed or self.scene is None or renderer.skip_animations or num_frames <= 0:
            return
        first, end = self.count, self.count + num_frames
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
        requested = self._requested(end)
        self.count = end
        frozen = self.scene.is_current_animation_frozen_frame()
        near_end = frozen or self.frames is None or end - self.first >= self.frames.total
        if not (requested or near_end):
            return
        visible = {id(item) for item in self.scene.get_mobject_family_members()}
        observation = {"labels": self.labels(camera, visible, self.moving), "objects": self.layout(camera, visible)}
        for target in requested:
            elapsed = (target["index"] - first) / camera.frame_rate if frozen else self.scene.last_t
            self._keep(target, observation, elapsed)
            self.taken[target["index"] - self.first] = {**observation, "elapsed": elapsed}
        if near_end:
            elapsed = (num_frames - 1) / camera.frame_rate if frozen else self.scene.last_t
            self._keep_last(observation, elapsed, end)
            self.ending = {**observation, "elapsed": elapsed}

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


def load_recorder(plan_path: str) -> Recorder | None:
    if not plan_path:
        return None
    try:
        return Recorder(json.loads(Path(plan_path).read_bytes()))
    except (OSError, ValueError, KeyError):
        return None


def install(marker: Path, recorder: Recorder | None, options: dict, failure: native_failure.Failure | None = None
            ) -> native_progress.Progress:
    """Observe Manim's play loop and draw only the frames that were asked for. A failure to observe only costs the
    observation."""
    from manim import config
    from manim.renderer.opengl_renderer import OpenGLRenderer
    from manim.scene.scene_file_writer import SceneFileWriter

    progress = native_progress.Progress(marker.with_name(native_progress.PROGRESS_FILE))
    progress.write(force=True)
    frames = native_frames.Frames(*(options.get("frames") or (None, None)), tick=progress.write)
    if recorder is not None:
        recorder.frames = frames
    reuse = native_progress.Reuse(recorder) if options.get("partialDirectory") else None
    if reuse is not None:
        config.partial_movie_dir = options["partialDirectory"]
        config.max_files_cached = int(options.get("maxPartialFiles", 400))

    finish, write_frame, is_cached = SceneFileWriter.finish, SceneFileWriter.write_frame, SceneFileWriter.is_already_cached

    def mark_encoding(writer):
        progress.encoding()
        try:
            marker.touch()
        except OSError:
            print("Could not record the final encoding stage.", file=sys.stderr)
        return finish(writer)

    def counted_frame(writer, frame, num_frames=1):
        write_frame(writer, frame, num_frames=num_frames)
        progress.frames_drawn(num_frames)

    def checked_cache(writer, name):
        # Without a kept folder every render starts empty, and only an animation of this very render can match.
        return is_cached(writer, name) and (reuse is None or reuse.check(
            Path(writer.partial_movie_directory) / f"{name}{config['movie_file_extension']}"))

    SceneFileWriter.finish = mark_encoding
    SceneFileWriter.write_frame = counted_frame
    SceneFileWriter.is_already_cached = checked_cache

    def observed(play):
        def with_scene(renderer, scene, *args, **kwargs):
            progress.animation_started(scene)
            before = progress.frames
            if reuse is not None:
                reuse.scene, reuse.hit = scene, None
            if recorder is not None:
                recorder.begin(scene)
                if not recorder.failed and recorder.references is None:
                    try:
                        recorder.bind(scene)
                    except Exception as error:
                        recorder.failed = True
                        print(f"Label capture unavailable ({type(error).__name__}).", file=sys.stderr)
            try:
                result = play(renderer, scene, *args, **kwargs)
                skipped = bool(renderer.skip_animations)
                if failure is not None:
                    try:
                        failure.check_points(scene)
                    except Exception as error:
                        print(f"Points could not be checked ({type(error).__name__}).", file=sys.stderr)
                if recorder is not None and not recorder.failed and skipped and reuse is not None and reuse.hit:
                    recorder.replay(reuse.hit["labels"])
                elif reuse is not None and not skipped and renderer.file_writer.partial_movie_files[-1]:
                    reuse.remember(renderer.file_writer, Path(renderer.file_writer.partial_movie_files[-1]),
                                   progress.frames - before, recorder.measurements() if recorder is not None else None)
                if skipped and reuse is not None and reuse.hit:
                    progress.animation_finished(reuse.hit["frames"])
                elif not (skipped and frames.partial):  # Those before the wanted part do not count.
                    progress.animation_finished(frames.total if skipped else None)
                return result
            finally:
                if recorder is not None:
                    recorder.scene_offset += getattr(scene, "duration", 0) or 0
                    recorder.scene = None
        return with_scene

    CairoRenderer.play = observed(CairoRenderer.play)
    OpenGLRenderer.play = observed(OpenGLRenderer.play)
    if recorder is not None:
        add_frame = CairoRenderer.add_frame

        def with_capture(renderer, frame, num_frames=1):
            try:
                recorder.record(renderer, num_frames)
            except Exception as error:
                recorder.failed = True
                print(f"Label capture unavailable ({type(error).__name__}).", file=sys.stderr)
            return add_frame(renderer, frame, num_frames)

        CairoRenderer.add_frame = with_capture
    native_frames.install(frames)
    return progress


def use_builtin_formulas() -> None:
    from manim import config
    from manim.mobject.text import tex_mobject

    def typeset(expression, environment=None, tex_template=None):
        return formula_typesetter.svg_file(str(expression), environment, config.get_dir("tex_dir"))

    tex_mobject.tex_to_svg_file = typeset


def render(*, section_source_hash: str | None = None) -> None:
    encoding_marker, plan_path, *manim_args = sys.argv[1:]
    if __version__ != "0.21.0":
        manim_cli(args=manim_args, prog_name="manim")
        return

    # This marker is never emitted by exports, generic previews or sandboxed jobs.
    if not plan_path and Path(encoding_marker).name == "preview-sections-encoding.started":
        import runpy

        sections = runpy.run_path(str(Path(__file__).with_name("section_preview_capture.py")))
        expected = section_source_hash or os.environ.get("MANIM_STUDIO_VERIFIED_PREVIEW_SOURCE")
        sections["install"](Path(encoding_marker).parent, Path(manim_args[-2]), expected)
    bound_frame_queue()
    marker = Path(encoding_marker)
    recorder = load_recorder(plan_path)
    options = native_progress.read_options(marker)
    if native_opengl.requested(manim_args):
        native_opengl.install()
    if options.get("formulas") == "builtin":
        use_builtin_formulas()
    failure = native_failure.install(marker.parent, manim_args)
    install(marker, recorder, options, failure)
    try:
        manim_cli(args=manim_args, prog_name="manim")
    finally:
        failure.save_notes()
        if recorder is not None:
            try:
                recorder.save(Path(plan_path).with_name("native-labels.json"))
            except (OSError, ValueError) as error:
                print(f"Label capture could not be saved ({type(error).__name__}).", file=sys.stderr)


if __name__ == "__main__":
    render()
