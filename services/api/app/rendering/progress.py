"""What a running ManimCE process is doing: progress for the user, and the limits that stop a hung render."""
from __future__ import annotations

import ast
import json
import math
import os
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import parse_positive_int_env
from ..native_progress import PROGRESS_FILE
from ..registry import COMPONENT_BY_ID
from ..schemas import RenderProgress, SourceMapEntry

if TYPE_CHECKING:
    from .manager import RenderManager

PUBLISH_SECONDS = 1.0
_PLAY_CALLS = frozenset({"play", "wait", "move_camera"})
_QUALITY_PIXELS = {"preview": 854 * 480, "production": 1920 * 1080}
_BAR = re.compile(r"(?:Animation|Waiting)\s+(\d+)\b[^\r\n]*?(\d{1,3})%\|")
_CONTROL = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class RenderStalled(TimeoutError):
    """The render process is alive but has not produced a frame or a log line for the stall limit."""


class RenderTimeLimit(TimeoutError):
    """The render was still working when it reached the total limit."""


@dataclass(frozen=True)
class Block:
    label: str
    node_id: str
    event_id: str | None = None


@dataclass(frozen=True)
class ScenePlan:
    """What the compiled scene will play, known before Manim starts."""

    animations: int | None = None
    seconds: float = 0.0
    frames: int = 0
    skipped: int = 0  # Frames that are played but not drawn, before the wanted part of the scene.
    pixels: int = _QUALITY_PIXELS["preview"]
    three_d: bool = False
    blocks: dict[int, Block] = field(default_factory=dict)

    def estimated_seconds(self) -> float:
        """A generous guess of the drawing time. Cairo needs about 2 ms of work per 1000 pixels of a busy frame;
        shaded 3D surfaces take several times longer. It only sets the limit, so it errs on the long side."""
        per_frame = .05 + self.pixels / 1_000_000 * (.9 if self.three_d else .25)
        return 60 + self.frames * per_frame + self.skipped * .02



def played_statements(code: str) -> tuple[list[tuple[int, int, int]] | None, bool]:
    """(first line, last line, plays) of every statement of construct() that plays or waits, and whether the scene
    is three-dimensional. None when the number of plays depends on running the code."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None, False
    scene = next((item for item in tree.body if isinstance(item, ast.ClassDef) and item.name == "GeneratedScene"), None)
    construct = next((item for item in (scene.body if scene else ()) if isinstance(item, ast.FunctionDef)
                      and item.name == "construct"), None)
    if scene is None or construct is None:
        return None, False
    three_d = any(isinstance(base, ast.Name) and base.id == "ThreeDScene" for base in scene.bases)
    statements = []
    for statement in construct.body:
        calls = [node for node in ast.walk(statement) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and node.func.attr in _PLAY_CALLS
                 and isinstance(node.func.value, ast.Name) and node.func.value.id == "self"]
        if calls and not isinstance(statement, ast.Expr):  # Inside a loop or a condition.
            return None, three_d
        if calls:
            statements.append((statement.lineno, statement.end_lineno or statement.lineno, len(calls)))
    return statements, three_d


def _block_names(metadata: dict[str, Any]) -> dict[str, str]:
    """What a block is called in a message: "Write · Text" for an animation block and the object wired into it."""
    graph = metadata.get("graph") or {}
    labels = {node["id"]: str(COMPONENT_BY_ID.get(node.get("componentId"), {}).get("name") or node["id"])
              for node in graph.get("nodes", []) if node.get("id")}
    names = dict(labels)
    for edge in graph.get("edges", []):
        source, target = edge.get("source"), edge.get("target")
        if source in labels and target in labels and names[target] == labels[target]:  # The first wire names it.
            names[target] = f"{labels[target]} · {labels[source]}"
    return names


def scene_plan(code: str, source_map: list[SourceMapEntry], metadata: dict[str, Any]) -> ScenePlan:
    profile = metadata.get("renderProfile") or {}
    events = metadata.get("timeline") or []
    seconds = max((float(item["start"]) + float(item["duration"]) for item in events), default=.2)
    statements, three_d = played_statements(code)
    width, height = profile.get("pixelWidth"), profile.get("pixelHeight")
    pixels = width * height if width and height else _QUALITY_PIXELS.get(profile.get("quality", "preview"), 854 * 480)
    names = _block_names(metadata)
    blocks: dict[int, Block] = {}
    for first, last, _ in statements or ():
        # Python reports the first line of a grouped call; the source map marks the animations inside it.
        played = list({entry.node_id: entry for entry in source_map
                       if entry.event_id is not None and first <= entry.start_line <= last}.values())
        if played:
            label = names.get(played[0].node_id, played[0].node_id)[:100]
            more = f" and {len(played) - 1} more" if len(played) > 1 else ""
            blocks[first] = Block(label + more, played[0].node_id, played[0].event_id)
        else:
            blocks[first] = Block("Wait", "")
    animations = None if statements is None else sum(plays for *_, plays in statements)
    fps, skipped = int(profile.get("frameRate", 30)), 0
    frames = math.ceil(seconds * fps)
    if part := profile.get("frames"):  # How many animations the part covers is known when they have been drawn.
        skipped, frames, seconds, animations = part[0], part[1] - part[0], (part[1] - part[0]) / fps, None
    return ScenePlan(animations=animations, seconds=seconds, frames=frames, skipped=skipped,
                     pixels=int(pixels), three_d=three_d, blocks=blocks)


def load_source_map(job_dir: Path) -> list[SourceMapEntry]:
    try:
        entries = json.loads((job_dir / "source-map.json").read_bytes())
        return [SourceMapEntry.model_validate(item) for item in entries]
    except (OSError, ValueError, TypeError):
        return []


@dataclass(frozen=True)
class RenderLimits:
    stall: float | None  # None: the process cannot report progress (the hosted sandbox), so only the total applies.
    startup: float | None
    total: float
    ceiling: float


def render_limits(manager: RenderManager, plan: ScenePlan, *, observable: bool) -> RenderLimits:
    floor, ceiling = float(manager.timeout_seconds), float(manager.ceiling_seconds)
    if not observable:
        return RenderLimits(None, None, ceiling, ceiling)
    stall = float(parse_positive_int_env("MANIM_STUDIO_RENDER_STALL_SECONDS", 90))
    # Importing Manim, building a font cache and typesetting formulas all happen before the first frame.
    return RenderLimits(stall, max(2 * stall, 180.0), min(ceiling, max(floor, plan.estimated_seconds())), ceiling)


def finalize_seconds(output_seconds: float) -> float:
    """Muxing copies the video, but holding the last frame for a longer narration encodes all of it again."""
    return min(1800.0, max(120.0, 60.0 + 4 * output_seconds))


def parse_manim_output(text: str) -> tuple[int, float] | None:
    """The last "Animation 12: ... 58%|" of Manim's own progress bars: animations before it, and its share."""
    bars = _BAR.findall(_CONTROL.sub("", text))
    return (int(bars[-1][0]), min(100, int(bars[-1][1])) / 100) if bars else None


class ProgressReader:
    """Turns the renderer's progress file (or, without one, its log) into what the job reports."""

    def __init__(self, plan: ScenePlan, media_dir: Path, log_path: Path, limits: RenderLimits, *,
                 clock=time.monotonic) -> None:
        self.plan, self.limits, self.clock = plan, limits, clock
        self.path, self.log_path = media_dir / PROGRESS_FILE, log_path
        self.started = self.active_at = clock()
        self.seen: tuple[Any, ...] = ()
        self.raw: dict[str, Any] = {}
        self.raw_bar: tuple[int, float] | None = None
        self.points: deque[tuple[float, int]] = deque(maxlen=40)
        self.percent = 0.0
        self.published_at = -math.inf
        self.published: RenderProgress | None = None

    def _signature(self) -> tuple[Any, ...]:
        parts: list[Any] = []
        for path in (self.path, self.log_path, self.path.with_name("encoding.started")):
            try:
                info = path.stat()
                parts.append((info.st_size, info.st_mtime_ns))
            except OSError:
                parts.append(None)
        return tuple(parts)

    def poll(self) -> None:
        now, signature = self.clock(), self._signature()
        if signature == self.seen:
            return
        self.seen, self.active_at = signature, now
        try:
            raw = json.loads(self.path.read_bytes())
            self.raw = raw if isinstance(raw, dict) else self.raw
        except (OSError, ValueError):  # Not written yet, or being replaced at this moment.
            if not self.raw:
                self._read_log()
                return
        drawn = int(self.raw.get("drawn") or 0)
        if not self.points or drawn != self.points[-1][1]:
            self.points.append((now, drawn))

    def _read_log(self) -> None:
        try:
            with self.log_path.open("rb") as stream:
                stream.seek(max(0, stream.seek(0, os.SEEK_END) - 4096))
                bar = parse_manim_output(stream.read().decode("utf-8", errors="replace"))
        except OSError:
            return
        self.raw_bar = bar or self.raw_bar

    def frames_per_second(self) -> float | None:
        recent = [point for point in self.points if point[0] >= self.clock() - 20]
        if len(recent) < 2 or recent[-1][0] - recent[0][0] < 1:
            return None
        return (recent[-1][1] - recent[0][1]) / (recent[-1][0] - recent[0][0])

    def progress(self) -> RenderProgress | None:
        if not self.raw:
            if self.raw_bar is None:
                return None
            completed, share = self.raw_bar
            if self.plan.animations:
                self.percent = max(self.percent, min(99.0, 100 * (completed + share) / self.plan.animations))
            return RenderProgress(percent=round(self.percent, 1) if self.plan.animations else None,
                                  completedAnimations=completed, totalAnimations=self.plan.animations)
        completed, frames = int(self.raw.get("completed") or 0), int(self.raw.get("frames") or 0)
        total = self.plan.animations
        encoding = self.raw.get("phase") == "encoding"
        if self.plan.frames:
            self.percent = max(self.percent, min(99.0, 100 * frames / self.plan.frames))
        speed = self.frames_per_second()
        left = max(0, self.plan.frames - frames)
        block = None if encoding else self.plan.blocks.get(int(self.raw.get("line") or 0))
        return RenderProgress(
            percent=99.0 if encoding else round(self.percent, 1) if self.plan.frames else None,
            completedAnimations=min(completed, total) if total else completed, totalAnimations=total,
            currentLabel=block.label if block else None, currentNodeId=(block.node_id or None) if block else None,
            etaSeconds=round(left / speed, 1) if speed and not encoding else None,
            framesPerSecond=round(speed, 1) if speed else None,
            cacheReusedAnimations=int(self.raw.get("reused") or 0),
        )

    def due(self) -> RenderProgress | None:
        """The progress to publish now, at most once a second and only when it changed."""
        now = self.clock()
        if now - self.published_at < PUBLISH_SECONDS:
            return None
        current = self.progress()
        if current is None or current == self.published:
            return None
        self.published, self.published_at = current, now
        return current

    def position(self) -> str:
        """Where the render is, for a message about why it was stopped."""
        current = self.progress()
        if current is None:
            return "before the first animation"
        if self.raw.get("phase") == "encoding":
            return "while the finished animations were joined"
        number = min(current.completed_animations + 1, current.total_animations or math.inf)
        place = f"at animation {number:.0f}" + (f" of {current.total_animations}" if current.total_animations else "")
        return place + (f" ({current.current_label})" if current.current_label else "")

    def check(self) -> None:
        """Raise when the render is hung or has used its time."""
        now = self.clock()
        idle, elapsed = now - self.active_at, now - self.started
        drawing = bool(self.raw.get("frames") or self.raw_bar)
        quiet = self.limits.stall if drawing else self.limits.startup
        if quiet is not None and idle > quiet:
            raise RenderStalled(f"The render stopped responding {self.position()}: no new frame for {idle:.0f} seconds.")
        total = self.limits.total
        if elapsed > total:
            speed = self.frames_per_second()
            left = max(0, self.plan.frames - int(self.raw.get("frames") or 0))
            # Measured speed beats the guess: a render that will finish in time may use the whole ceiling.
            if speed and elapsed + left / speed <= self.limits.ceiling and elapsed <= self.limits.ceiling:
                return
            current = self.progress()
            share = f", with {current.percent:.0f}% drawn" if current is not None and current.percent else ""
            raise RenderTimeLimit(f"The render reached its limit of {min(elapsed, self.limits.ceiling):.0f} seconds "
                                  f"{self.position()}{share}.")
