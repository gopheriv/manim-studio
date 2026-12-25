"""Progress and animation reuse for a native ManimCE 0.21 render. Imported by the launcher in the render process.

The renderer writes one small JSON file. It is immune to the wrapped progress bars that Manim prints, it works the same
for Cairo and OpenGL, and its modification time tells the worker that frames are still being drawn."""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import sys
import time
from pathlib import Path

PROGRESS_FILE = "progress.json"
OPTIONS_FILE = "render-options.json"
WRITE_SECONDS = .25


def read_options(marker: Path) -> dict:
    try:
        options = json.loads(marker.with_name(OPTIONS_FILE).read_bytes())
        return options if isinstance(options, dict) else {}
    except (OSError, ValueError):
        return {}


def replace_json(path: Path, payload: dict) -> bool:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
        for _ in range(5):
            try:
                temporary.replace(path)
                return True
            except PermissionError:  # Windows refuses to replace a file that the worker is reading right now.
                time.sleep(.01)
    except (OSError, ValueError):
        pass
    temporary.unlink(missing_ok=True)
    return False


def construct_line(scene) -> int | None:
    """The line of the generated construct() that is running, which the worker maps back to a block."""
    code = scene.construct.__func__.__code__
    frame = inspect.currentframe()
    try:
        while frame is not None and frame.f_code is not code:
            frame = frame.f_back
        return frame.f_lineno if frame is not None else None
    finally:
        del frame


class Progress:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.completed = self.reused = self.frames = 0
        self.drawn = 0  # Frames of this run; the others came from animations rendered earlier.
        self.line: int | None = None
        self.phase = "starting"
        self.written = 0.0

    def write(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self.written < WRITE_SECONDS:
            return
        self.written = now
        replace_json(self.path, {"phase": self.phase, "completed": self.completed, "reused": self.reused,
                                 "frames": self.frames, "drawn": self.drawn, "line": self.line})

    def animation_started(self, scene) -> None:
        self.phase, self.line = "animating", construct_line(scene)
        self.write(force=self.completed == 0)

    def frames_drawn(self, count: int) -> None:
        self.frames += count
        self.drawn += count
        self.write()

    def animation_finished(self, reused_frames: int | None) -> None:
        self.completed += 1
        if reused_frames is not None:
            self.reused += 1
            self.frames += reused_frames
        self.write()

    def encoding(self) -> None:
        self.phase = "encoding"
        self.write(force=True)


def accumulates(scene, animations=None) -> bool:
    """Whether skipping the frames of this animation would leave the scene in another state.

    Manim advances a cached animation in one step. That is exact for animations and for updaters that compute their
    object from the current values, but not for updaters that add something each frame (dt updaters, traced paths,
    a turning camera) or that detach themselves on their first call (labels that follow until they are shown)."""
    if scene.updaters:
        return True
    roots = [*scene.mobjects, *scene.foreground_mobjects,
             *(item.mobject for item in (scene.animations if animations is None else animations) or ()
               if getattr(item, "mobject", None) is not None)]
    for root in roots:
        for item in root.get_family():
            if item.has_time_based_updater() or any(getattr(updater, "__name__", "") == "stop_following"
                                                    for updater in item.get_updaters()):
                return True
    return False


class Reuse:
    """Animations of earlier drafts of this scene, each with a sidecar that proves the file is complete.

    Manim alone would reuse any file with the right name, including one that was cut off when a render was stopped."""

    def __init__(self, recorder) -> None:
        self.recorder = recorder
        self.scene = None
        self.hit: dict | None = None
        self.pending: list[tuple[Path, dict]] = []
        self.verified: set[Path] = set()

    def check(self, path: Path) -> bool:
        self.hit = None
        if self.scene is None or accumulates(self.scene) or not path.is_file():
            return False
        try:
            sidecar = json.loads(path.with_suffix(".json").read_bytes())
            if sidecar["size"] != path.stat().st_size or (path not in self.verified and sidecar["sha256"] != _digest(path)):
                return False
            if type(sidecar["frames"]) is not int or sidecar["frames"] < 0:
                return False
            if self.recorder is not None and not self.recorder.can_replay(sidecar["labels"]):
                return False
        except (OSError, ValueError, KeyError, TypeError):
            return False
        self.hit = sidecar
        self.verified.add(path)
        for used in (path, path.with_suffix(".json")):  # Manim deletes the files that were not used for the longest time.
            os.utime(used)
        return True

    def remember(self, writer, path: Path, frames: int, labels: dict | None) -> None:
        self.verified.discard(path)
        self.pending.append((path, {"frames": frames, "labels": labels}))
        self.flush(writer)

    def flush(self, writer) -> None:
        waiting = []
        for path, sidecar in self.pending:
            if str(path) in writer._inflight_by_path:  # Still being encoded.
                waiting.append((path, sidecar))
                continue
            try:
                replace_json(path.with_suffix(".json"), {**sidecar, "size": path.stat().st_size, "sha256": _digest(path)})
            except OSError as error:
                print(f"An animation could not be kept for reuse ({type(error).__name__}).", file=sys.stderr)
        self.pending = waiting


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
