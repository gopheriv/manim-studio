"""Time-addressable geometry for the supported Cairo scene subset.

One moment of a scene is worked out in the order of `_Evaluation.scene`: the values of the trackers, the parameters that follow
them, the shape of every block (scene_shapes.py), the traces, and last what the animations have done to each block by then."""
from __future__ import annotations

import hashlib
import math
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from struct import Struct
from threading import Lock
from typing import Any, Literal

from pydantic import Field

from .analytic_motion import analytic_path
from .bindings import PROPERTIES, limits, live_objects, source_ids, split_key, value_of, with_value
from .catalog.animation import ANIMATION_GROUP_KINDS
from .expression_values import bounded_value, complex_value, expression_value, parse_expression
from .ir import AnimationSceneIR, IREvent
from .path_geometry import Affine, Bounds, Point, box_path, morph_paths, move_point, subdivide_paths, trim_paths
from .registry import ANALYTIC_PATH_KINDS as PATH_KINDS
from .registry import COMPONENT_BY_ID
from .scene_shapes import APPROXIMATE_SHAPES, DATA_VALUE_KINDS, LIVE_AXES_DEPENDENTS, SHAPES, Blocks, Geometry, ObjectFidelity, Spatial
from .schemas import StrictModel, preset_pixel_dimensions
from .shape_geometry import APPROXIMATE_DERIVED
from .spatial_geometry import CAMERA_ACTIONS, FIXED_ACTIONS, SPATIAL_SHAPES, Camera
from .temporal import event_end, is_3d_camera_kind
from .verification.written_formula import read_formula

FramePlacement = Literal["hidden", "inside", "crossing", "outside"]

_INTRODUCERS = {
    "fade_in",
    "create",
    "write",
    "grow",
    "motion_draw_border_then_fill",
    "motion_grow_arrow",
    *FIXED_ACTIONS,
}
_REVEALS = (_INTRODUCERS - FIXED_ACTIONS) | {"fade_out", "uncreate"}
_MOVES = {"shift", "move_to", "move_along_path", "scale", "rotate", "apply_matrix"}
_TRANSFORMS = {"transform", "replacement_transform", "transform_matching_tex"}
_REPLACERS = {"replacement_transform", "transform_matching_tex"}
_ACTIONS = _REVEALS | _MOVES | _TRANSFORMS | {
    "motion_animate_style",
    "motion_apply_pointwise_function",
    "motion_apply_complex_function",
    "indicate",
    "circumscribe",
    "animate_tracker",
    "wait",
    *ANIMATION_GROUP_KINDS,
    *CAMERA_ACTIONS,
    *FIXED_ACTIONS,
}
_HIGHLIGHT_GOLD = "#f7d046"
# What goes wrong when an expression has no value at a point or a block is missing a part: the block is reported, not the scene.
_NOT_DRAWABLE = (ValueError, ArithmeticError, KeyError)


def preview_support(kind: str, behavior: str) -> Literal["exact", "approximate", "native"]:
    """How Fast geometry shows a block: as Manim draws it, roughly, or not at all."""
    if behavior == "animation":
        return "exact" if kind in _ACTIONS else "native"
    if kind in APPROXIMATE_SHAPES | APPROXIMATE_DERIVED | SPATIAL_SHAPES:
        return "approximate"
    return "exact" if behavior != "object" or kind in SHAPES | DATA_VALUE_KINDS | PATH_KINDS else "native"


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
    transform: Affine
    bounds: Bounds
    color: str
    fill_opacity: float = Field(alias="fillOpacity")
    stroke_opacity: float = Field(alias="strokeOpacity")
    visible: bool
    frame_placement: FramePlacement = Field(alias="framePlacement")
    fidelity: ObjectFidelity = "exact"
    # The lines of a 3D model, without its faces.
    wire: bool = Field(default=False, exclude_if=lambda value: not value)
    # What the parameters that follow an expression are at this moment.
    bound: dict[str, float | str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    # Only for blocks that can be placed: the point their placement holds on to, before any animation and at this time.
    pivot: Point | None = Field(default=None, exclude_if=lambda value: value is None)
    pivot_now: Point | None = Field(default=None, alias="pivotNow", exclude_if=lambda value: value is None)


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


def mix_colors(first: str, second: str, alpha: float) -> str:
    channels = [
        round(int(first[index : index + 2], 16) * (1 - alpha) + int(second[index : index + 2], 16) * alpha)
        for index in (1, 3, 5)
    ]
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def _followed_parameters(ir: AnimationSceneIR, node_id: str, time: float,
                         tracker_values_at: Callable[[float], dict[str, float]]) -> dict[str, Any]:
    """A block's parameters with its bindings worked out for one moment."""
    node = next(item for item in ir.nodes if item.id == node_id)
    component = COMPONENT_BY_ID[node.component_id]
    parameters = dict(node.parameters)
    boxes: dict[str, Bounds] = {}

    def read(source: str, name: str) -> float:
        if name == "value":
            return tracker_values_at(time)[source]
        if source not in boxes:
            # Where the other block is at that moment, with its own animations and bindings.
            shown = _Evaluation(_scene_of(ir, source), time, None, "").scene()
            box = next((item.bounds for item in shown.objects if item.node_id == source), None)
            if box is None:
                raise ValueError("Following this block needs a Manim frame.")
            boxes[source] = box
        return PROPERTIES[name][1](boxes[source])

    for key, binding in (node.bindings or {}).items():
        values = {name: read(source.node_id, source.property) for name, source in binding.sources.items()}
        value = bounded_value(parse_expression(read_formula(binding.expression, set(values)), set(values)), values)
        if component["parameters"][split_key(key)[0]]["type"] == "color":
            first, second = binding.colors or ("#ffffff", "#ffffff")
            parameters = with_value(parameters, key, mix_colors(first, second, min(max(value, 0.0), 1.0)))
        else:
            low, high = limits(component, key)
            parameters = with_value(parameters, key, min(max(value, low), high))
    return parameters


def _scene_of(ir: AnimationSceneIR, node_id: str) -> AnimationSceneIR:
    """The part of the scene that decides where one block is: what it is made of, what moves it and what those need."""
    sources: dict[str, set[str]] = {node.id: source_ids(node.bindings or {}) for node in ir.nodes}
    movers: dict[str, set[str]] = {}
    animations = {node.id for node in ir.nodes if node.behavior == "animation"}
    for edge in ir.connections:
        sources[edge.target.node_id].add(edge.source.node_id)
        if edge.target.node_id in animations:
            movers.setdefault(edge.source.node_id, set()).add(edge.target.node_id)
    kept, waiting = {node_id}, [node_id]
    while waiting:
        current = waiting.pop()
        for other in (sources[current] | movers.get(current, set())) - kept:
            kept.add(other)
            waiting.append(other)
    return ir.model_copy(update={
        "nodes": tuple(node for node in ir.nodes if node.id in kept),
        "connections": tuple(edge for edge in ir.connections if edge.source.node_id in kept and edge.target.node_id in kept),
        "events": tuple(event for event in ir.events if event.node_id in kept),
    })


def _seen_in_space(kinds: Iterable[str]) -> bool:
    """Whether the compiled scene starts with the turned camera of a 3D scene (compilation/compiler.py)."""
    return any(kind.startswith("three_d_") or is_3d_camera_kind(kind) for kind in kinds)


def _camera_at(actions: list[_ScheduledAction], nodes: dict[str, Any], time: float) -> Camera:
    camera = Camera()
    for action in actions:
        if action.kind not in CAMERA_ACTIONS or time < action.start:
            continue
        p = nodes[action.node_id].parameters
        if action.kind == "camera_set_orientation":
            camera = Camera.of(p)
        elif action.kind == "camera_move":
            camera = camera.towards(Camera.of(p), _progress(action.start, action.duration, time, action.easing))
        else:
            camera = camera.turned(str(p["axis"]), float(p["degrees_per_second"]) * min(time - action.start, action.duration))
    return camera


def _look(shape: Geometry, camera: Camera, fixed: str | None) -> None:
    """A flat block in a 3D scene lies in the plane z = 0 unless it is fixed to the picture."""
    spatial = isinstance(shape, Spatial)
    if fixed is None:
        if not spatial:
            shape.paths = camera.project([[(x, y, 0.0) for x, y in path] for path in shape.paths])
        return
    if spatial:
        shape.paths = [[(x, y) for x, y, _ in line] for line in shape.model]  # type: ignore[attr-defined]
    if fixed == "camera_fixed_orientation":
        # It keeps facing the viewer while its middle stays at its place in space.
        x, y = shape.center()
        height = 0.0
        if spatial:
            heights = [point[2] for line in shape.model for point in line]  # type: ignore[attr-defined]
            height = (min(heights) + max(heights)) / 2
        (to_x, to_y), = camera.project([[(x, y, height)]])[0]
        shape.paths = [[(px - x + to_x, py - y + to_y) for px, py in path] for path in shape.paths]


def _topological_node_ids(ir: AnimationSceneIR) -> list[str]:
    by_id = {node.id: node for node in ir.nodes}
    incoming = {node_id: 0 for node_id in by_id}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in by_id}
    for edge in ir.connections:
        incoming[edge.target.node_id] += 1
        outgoing[edge.source.node_id].append(edge.target.node_id)
    for node in ir.nodes:
        for source in source_ids(node.bindings or {}):
            incoming[node.id] += 1
            outgoing[source].append(node.id)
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


_PACK_POINT = Struct("!dd")
_PACK_TIME = Struct("!d")


def _trace_base_key(shape: Geometry) -> bytes:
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
        self.digest = hashlib.sha256(canonical).hexdigest()
        self._history = _TraceHistory()

    def at(self, time: float) -> EvaluatedScene:
        return _Evaluation(self._ir, time, self._history, self.digest).scene()


def evaluate_scene(ir: AnimationSceneIR, time: float) -> EvaluatedScene:
    """Independent evaluation for callers without an immutable, prepared scene."""
    return _Evaluation(ir, time, None, None).scene()


class _Evaluation:
    """One scene at one moment."""

    def __init__(self, ir: AnimationSceneIR, time: float, history: _TraceHistory | None, digest: str | None) -> None:
        self.ir, self.history, self.digest = ir, history, digest
        self.blocks = Blocks(ir)
        self.nodes, self.kinds, self.first_input = self.blocks.nodes, self.blocks.kinds, self.blocks.first_input
        self.warnings: list[EvaluationWarning] = []
        self.warned: set[tuple[str, str, str]] = set()
        self.duration = float(max((event_end(event) for event in ir.events), default=Decimal(".2")))
        self.time = min(time, self.duration)
        self.generation = history.begin_frame(self.time) if history is not None else 0
        self.ordered_ids = _topological_node_ids(ir)
        self.actions = _flatten_events(list(ir.events), self.nodes, self.kinds, self.blocks.inputs)
        self.tracker_actions = [action for action in self.actions if action.kind == "animate_tracker"]
        self.actions_on: dict[str, list[_ScheduledAction]] = {}
        for action in self.actions:
            if target := self.first_input(action.node_id, "object"):
                self.actions_on.setdefault(target, []).append(action)
        # Blocks that show their last sure picture, because an animation on them needs Manim.
        self.frozen: set[str] = set()
        # Blocks with a parameter that follows an expression, and what those parameters are now.
        self.live: set[str] = set()
        self.bound: dict[str, dict[str, float | str]] = {}
        # Blocks that a 3D camera does not move.
        self.fixed: dict[str, str] = {}

    def scene(self) -> EvaluatedScene:
        config = self._configuration()
        frame_width = config["frame_width"]
        # Cairo derives its scene height from the raster aspect ratio and frame width.
        frame_height = frame_width / _aspect_ratio(config)
        self._freeze_what_needs_manim()
        self.blocks.trackers = self._trackers_at(self.time)
        if any(node.bindings for node in self.ir.nodes):
            self._follow_expressions()
        self.blocks.work_out_values(self.ordered_ids)
        self._freeze_on_moving_paths()
        camera = _camera_at(self.actions, self.nodes, self.time) if _seen_in_space(self.kinds.values()) else None
        self._draw(camera or Camera(), (frame_width / 2, frame_height / 2))
        self._trace()
        objects = self._played(camera, frame_width, frame_height)
        return EvaluatedScene(
            supported=not self.warnings,
            partial=bool(self.warnings) and any(item.fidelity != "unavailable" for item in objects),
            time=self.time,
            duration=self.duration,
            irDigest=self.digest if self.digest is not None else self.ir.digest(),
            frameWidth=frame_width,
            frameHeight=frame_height,
            background=config["background"],
            objects=objects,
            warnings=self.warnings,
        )

    def _warn(self, node_id: str, operation: str, category: Literal["stateful", "unsupported"], message: str) -> None:
        key = (node_id, operation, message)
        if key not in self.warned:
            self.warned.add(key)
            self.warnings.append(EvaluationWarning(nodeId=node_id, operation=operation, category=category, message=message))

    def _configuration(self) -> dict[str, Any]:
        """The scene's settings with those of its setting blocks. Reports the blocks that Fast geometry cannot show."""
        config = self.ir.config.model_dump()
        for node in self.ir.nodes:
            kind, p = self.kinds[node.id], node.parameters
            if node.behavior == "scene":
                config.update({name: p[name] for name in _SETTINGS.get(kind, ())})
            elif node.behavior == "animation" and kind not in _ACTIONS:
                stateful = kind.startswith("camera_") or "trace" in kind
                self._warn(node.id, kind, "stateful" if stateful else "unsupported", f"{self.blocks.name(node.id)} needs a Manim frame.")
            elif node.behavior == "object" and kind not in SHAPES | DATA_VALUE_KINDS | PATH_KINDS:
                self._warn(node.id, kind, "stateful" if kind.startswith("binding_") else "unsupported",
                           f"{self.blocks.name(node.id)} needs a Manim frame.")
        return config

    def _freeze_what_needs_manim(self) -> None:
        """Finds the animations that depend on what live blocks did before, without blanking unrelated blocks."""
        live_on_axes: dict[str, set[str]] = {}
        for node in self.ir.nodes:
            if self.kinds[node.id] in LIVE_AXES_DEPENDENTS and (axes_id := self.first_input(node.id, "axes")):
                live_on_axes.setdefault(axes_id, set()).add(node.id)
        for action in self.actions:
            target = self.first_input(action.node_id, "object")
            if action.kind not in _ACTIONS:
                if target:
                    self.frozen.add(target)
                continue
            if target in live_on_axes and action.kind in _MOVES - {"move_along_path"}:
                self._warn(action.node_id, action.kind, "stateful", "Moving axes with live points need a Manim frame.")
                self.frozen.update(live_on_axes[target])
            if action.kind == "move_along_path" and self._path_of(action) is None:
                self._warn(action.node_id, action.kind, "unsupported", "This path needs a Manim frame.")
                if target:
                    self.frozen.add(target)
            if target and self.kinds.get(target) == "point_on_graph" and self._moves_with_its_tracker(target, action):
                self._warn(action.node_id, action.kind, "stateful", "A live point animated with its tracker needs a Manim frame.")
                self.frozen.add(target)

    def _path_of(self, action: _ScheduledAction) -> str | None:
        path_id = self.first_input(action.node_id, "path")
        return path_id if path_id is not None and self.kinds.get(path_id) in PATH_KINDS else None

    def _moves_with_its_tracker(self, point_id: str, action: _ScheduledAction) -> bool:
        tracker_id = self.first_input(point_id, "tracker")
        roots = self._tracker_roots(tracker_id) if tracker_id else set()
        start, end = Decimal(str(action.start)), Decimal(str(action.start)) + Decimal(str(action.duration))
        return any(
            Decimal(str(item.start)) < end and start < Decimal(str(item.start)) + Decimal(str(item.duration))
            for item in self.tracker_actions if self.first_input(item.node_id, "tracker") in roots
        )

    def _tracker_roots(self, node_id: str) -> set[str]:
        """The trackers that a tracker expression is calculated from."""
        roots: set[str] = set()
        waiting, seen = [node_id], set()
        while waiting:
            current = waiting.pop()
            if current in seen:
                continue
            seen.add(current)
            if self.kinds.get(current) == "scalar_tracker":
                roots.add(current)
            elif self.kinds.get(current) == "binding_tracker_expression":
                waiting.extend(parent for handle in ("left", "right") if (parent := self.first_input(current, handle)))
        return roots

    def _trackers_at(self, time: float) -> dict[str, float]:
        values = {node.id: float(node.parameters["value"]) for node in self.ir.nodes if self.kinds[node.id] == "scalar_tracker"}
        for action in self.tracker_actions:
            if action.start <= time:
                source = self.first_input(action.node_id, "tracker")
                if source and source in values:
                    target = float(self.nodes[action.node_id].parameters["target_value"])
                    values[source] += (target - values[source]) * _progress(action.start, action.duration, time, action.easing)
        for node_id in self.ordered_ids:
            if self.kinds[node_id] == "binding_tracker_expression":
                left, right = self.first_input(node_id, "left"), self.first_input(node_id, "right")
                if left in values:
                    tree = parse_expression(self.nodes[node_id].parameters["expression"], {"a", "b"})
                    values[node_id] = bounded_value(tree, {"a": values[left], "b": values.get(right, 0.0) if right else 0.0})
        return values

    def _follow_expressions(self) -> None:
        """Gives every block with bindings the parameters it has at this moment."""
        fed_by = {node_id: {source for ids in self.blocks.sources(node_id).values() for source in ids}
                  for node_id in self.nodes if self.nodes[node_id].behavior == "object"}
        self.live = live_objects([node.id for node in self.ir.nodes if node.bindings], fed_by)
        busy = {node_id: action.start for action in self.actions if (node_id := self.first_input(action.node_id, "object"))
                and action.start <= self.time < action.start + action.duration}
        for node_id in self.ordered_ids:
            if not self.nodes[node_id].bindings:
                continue
            try:
                # While an animation shows a block, the block stays as it was when the animation began.
                parameters = _followed_parameters(self.ir, node_id, busy.get(node_id, self.time), self._trackers_at)
            except _NOT_DRAWABLE as error:
                self._warn(node_id, self.kinds[node_id], "unsupported", str(error))
                self.frozen.add(node_id)
                continue
            self.nodes[node_id] = self.nodes[node_id].model_copy(update={"parameters": parameters})
            self.bound[node_id] = {key: value_of(parameters, key) for key in self.nodes[node_id].bindings or {}}

    def _freeze_on_moving_paths(self) -> None:
        for node_id, kind in self.kinds.items():
            if kind not in PATH_KINDS:
                continue
            travellers = [action for action in self.actions
                          if action.kind == "move_along_path" and self.first_input(action.node_id, "path") == node_id]
            if travellers and any(action.kind in _MOVES - {"move_along_path"} for action in self.actions_on.get(node_id, [])):
                self._warn(node_id, kind, "stateful", "Transformed motion paths need a Manim frame.")
                self.frozen.update(target for action in travellers if (target := self.first_input(action.node_id, "object")))

    def _draw(self, camera: Camera, half_frame: Point) -> None:
        for node_id in self.ordered_ids:
            kind = self.kinds[node_id]
            if kind not in SHAPES | PATH_KINDS or kind == "binding_trace_path":
                continue
            try:
                self.blocks.draw(node_id, camera, half_frame)
            except _NOT_DRAWABLE as error:
                self._warn(node_id, kind, "unsupported", str(error))

    def _trace(self) -> None:
        """The paths that blocks have drawn so far. They are the same whichever way the author moves through time."""
        for trace_id in self.ordered_ids:
            if self.kinds[trace_id] != "binding_trace_path":
                continue
            source_id = self.first_input(trace_id, "object")
            if source_id is None or source_id not in self.blocks.geometry:
                self._warn(trace_id, "binding_trace_path", "stateful", "Trace Path requires a supported source object.")
                continue
            if source_id in self.live:
                self._warn(trace_id, "binding_trace_path", "stateful",
                           "The trace of a block that follows an expression needs a Manim frame.")
                continue
            try:
                points = self._traced_points(trace_id, source_id)
            except _NOT_DRAWABLE as error:
                self._warn(trace_id, "binding_trace_path", "stateful", str(error))
                continue
            self.blocks.geometry[trace_id] = Geometry(paths=[points], color=str(self.nodes[trace_id].parameters["color"]))

    def _traced_points(self, trace_id: str, source_id: str) -> list[Point]:
        time, actions = self.time, self.actions_on.get(trace_id, [])
        begin = actions[0].start if actions and actions[0].kind in _INTRODUCERS else 0.0
        trail_seconds = float(self.nodes[trace_id].parameters.get("trail_seconds", 0.0))
        if trail_seconds > 0.0:
            begin = max(begin, time - trail_seconds)
        if time <= begin + 1e-9:
            x, y = self._center_at(source_id, time)
            return [(x, y), (x + 1e-4, y)]
        steps = 96
        times = [begin + (time - begin) * i / steps for i in range(steps + 1)]
        for action in self.actions:
            times.extend(edge for edge in (action.start, action.start + action.duration) if begin + 1e-9 < edge < time - 1e-9)
        times.sort()
        distinct: list[float] = []
        for sample in times:
            if not distinct or sample - distinct[-1] > 1e-9:
                distinct.append(sample)
        if self.history is None:
            return [self._center_at(source_id, sample) for sample in distinct]
        # These two kinds compute centers from the IR and sample time only. Other sources clone the base
        # geometry constructed for this outer playhead.
        free = self.kinds[source_id] in {"point_on_graph", "binding_parametric_point"}
        base = b"" if free else _trace_base_key(self.blocks.geometry[source_id])
        return self.history.centers(self.generation, source_id, base, distinct, self._center_at)

    def _center_at(self, node_id: str, time: float) -> Point:
        """Where the middle of a block is at any moment."""
        kind, p = self.kinds[node_id], self.nodes[node_id].parameters
        if kind in {"binding_parametric_point", "point_on_graph"}:
            at = self._trackers_at(time).get(self.first_input(node_id, "tracker"), 0.0)
            axes_id = self.first_input(node_id, "axes")
            if kind == "point_on_graph":
                return self.blocks.coordinates(axes_id, at, expression_value(parse_expression(p["expression"], {"x"}), {"x": at}))
            x, y = (bounded_value(parse_expression(p[name], {"t"}), {"t": at}) for name in ("x_expression", "y_expression"))
            return self.blocks.coordinates(axes_id, x, y) if axes_id in self.nodes else (x, y)
        shape = self.blocks.geometry[node_id].clone()
        for action in self.actions_on.get(node_id, []):
            if time >= action.start and action.kind in _MOVES:
                self._move(shape, action, _progress(action.start, action.duration, time, action.easing))
        return shape.center()

    def _played(self, camera: Camera | None, frame_width: float, frame_height: float) -> list[EvaluatedObject]:
        """Every block with what its animations have done to it by now, as the picture shows it."""
        geometry, objects = self.blocks.geometry, []
        whole = {node_id: shape.clone() for node_id, shape in geometry.items()}
        revealed = self._replacements_shown_at()
        for node_id in self.ordered_ids:
            if node_id not in geometry:
                continue
            shape = geometry[node_id]
            if node_id in self.frozen:
                shape.fidelity = "frozen"
            shape.visible = self._shown_at_first(node_id, revealed.get(node_id))
            for action in self.actions_on.get(node_id, []):
                if self.time >= action.start:
                    self._play(action, node_id, shape, whole)
            if camera is not None:
                _look(shape, camera, self.fixed.get(node_id))
            bounds = shape.bounds()
            if not all(math.isfinite(value) and abs(value) <= 10**9 for value in bounds):
                self._warn(node_id, self.kinds[node_id], "unsupported", "Geometry exceeds approximate preview's coordinate range.")
                continue
            # The stage's handles work on the flat picture, not on one seen at an angle.
            pivot = shape.pivot if camera is None else None
            objects.append(EvaluatedObject(
                nodeId=node_id,
                paths=shape.paths,
                closed=shape.closed,
                bounds=bounds,
                position=shape.seen_center(),
                transform=shape.placed_affine(),
                color=shape.color,
                fillOpacity=shape.fill,
                strokeOpacity=shape.stroke,
                visible=shape.visible,
                framePlacement=_frame_placement(bounds, frame_width, frame_height, shape.visible, max(shape.fill, shape.stroke)),
                fidelity=shape.fidelity,
                wire=isinstance(shape, Spatial),
                bound=self.bound.get(node_id, {}),
                pivot=pivot,
                pivotNow=move_point(shape.affine, pivot) if pivot else None,
            ))
        return objects

    def _replacements_shown_at(self) -> dict[str, float]:
        """When a block that replaces another one becomes visible."""
        shown: dict[str, float] = {}
        for action in self.actions:
            if action.kind in _REPLACERS and (target := self.first_input(action.node_id, "target")):
                end = action.start + action.duration
                shown[target] = min(end, shown.get(target, end))
        return shown

    def _shown_at_first(self, node_id: str, replaces_at: float | None) -> bool:
        """Whether a block is in the picture before its own animations are counted."""
        actions = self.actions_on.get(node_id, [])
        if actions and actions[0].kind in _INTRODUCERS:
            return False
        if replaces_at is not None and (not actions or actions[0].start >= replaces_at):
            return self.time >= replaces_at
        return bool(actions)

    def _play(self, action: _ScheduledAction, node_id: str, shape: Geometry, whole: dict[str, Geometry]) -> None:
        kind = action.kind
        if kind not in _ACTIONS:
            shape.fidelity = "frozen"
            return
        if self.kinds[node_id] == "point_on_graph" and kind not in {"fade_in", "fade_out", "create", "uncreate"}:
            self._warn(action.node_id, kind, "stateful", "Transforms on a live point need a Manim frame.")
            shape.fidelity = "frozen"
            return
        alpha = _progress(action.start, action.duration, self.time, action.easing)
        try:
            if kind in _MOVES:
                if not self._move(shape, action, alpha):
                    shape.fidelity = "frozen"
            elif kind in FIXED_ACTIONS:
                shape.visible = True
                self.fixed[node_id] = kind
            elif kind in _REVEALS:
                _reveal(shape, kind, alpha, traced=self.kinds[node_id] == "binding_trace_path")
            elif kind in _TRANSFORMS:
                target = whole.get(self.first_input(action.node_id, "target") or "")
                if target is None:
                    self._warn(action.node_id, kind, "unsupported", "Transform target needs a Manim frame.")
                    shape.fidelity = "frozen"
                else:
                    _turn_into(shape, target, kind, alpha)
            else:
                _change(shape, kind, self.nodes[action.node_id].parameters, alpha)
        except _NOT_DRAWABLE as error:
            self._warn(action.node_id, kind, "unsupported", str(error))
            shape.fidelity = "frozen"

    def _move(self, shape: Geometry, action: _ScheduledAction, alpha: float) -> bool:
        """False when the block cannot be moved without Manim."""
        kind, p = action.kind, self.nodes[action.node_id].parameters
        if kind == "apply_matrix":
            m = p["matrix"]
            shape.transform((1.0 + (float(m[0][0]) - 1.0) * alpha, float(m[0][1]) * alpha,
                             float(m[1][0]) * alpha, 1.0 + (float(m[1][1]) - 1.0) * alpha))
            return True
        x, y = shape.center()
        if kind == "move_along_path":
            path_id = self._path_of(action)
            if path_id is None:
                return False
            motion = analytic_path(self.ir, path_id)
            to_x, to_y = motion.position(alpha * motion.duration)
            shape.transform(_SAME, (to_x - x, to_y - y))
        elif kind == "shift":
            shape.transform(_SAME, (float(p["x"]) * alpha, float(p["y"]) * alpha))
        elif kind == "move_to":
            shape.transform(_SAME, ((float(p["x"]) - x) * alpha, (float(p["y"]) - y) * alpha))
        elif kind == "scale":
            _scale(shape, 1.0 + (float(p["factor"]) - 1.0) * alpha)
        else:
            angle = float(p["angle"]) * alpha
            a, b, c, d = math.cos(angle), -math.sin(angle), math.sin(angle), math.cos(angle)
            shape.transform((a, b, c, d), (x - a * x - b * y, y - c * x - d * y))
        return True


_SAME = (1.0, 0.0, 0.0, 1.0)
_SETTINGS = {
    "scene_configure_camera": ("frame_width", "frame_height"),
    "scene_set_background": ("background",),
    "scene_set_frame_rate": ("frame_rate",),
    "scene_configure_resolution": ("pixel_width", "pixel_height"),
}


def _aspect_ratio(config: dict[str, Any]) -> float:
    width, height = preset_pixel_dimensions(config["quality"])
    if config["pixel_width"] is not None and config["pixel_height"] is not None:
        width, height = config["pixel_width"], config["pixel_height"]
    return width / height


def _scale(shape: Geometry, factor: float) -> None:
    """Around its middle, in all three dimensions."""
    x, y = shape.center()
    shape.transform((factor, 0.0, 0.0, factor), (x - factor * x, y - factor * y), factor)


def _keep_part(shape: Geometry, end: float) -> None:
    """Only the first part of the outline."""
    if part := trim_paths(shape.paths, shape.closed, 0.0, end):
        shape.paths, shape.closed = part, False


def _reveal(shape: Geometry, kind: str, alpha: float, *, traced: bool) -> None:
    """The animations that bring a block into the picture or take it out."""
    if kind == "fade_in":
        shape.visible = True
        shape.stroke = alpha * shape.base_stroke
        shape.fill *= alpha
    elif kind == "fade_out":
        shape.visible = alpha < 1.0
        if shape.visible:
            shape.stroke *= 1.0 - alpha
            shape.fill *= 1.0 - alpha
    elif kind == "uncreate" and traced:
        shape.visible = alpha < 1.0
        if shape.visible:
            shape.stroke *= 1.0 - alpha
    elif kind == "uncreate":
        if alpha >= 1.0:
            shape.visible = False
        elif alpha > 0.0:
            shape.visible = True
            _keep_part(shape, 1.0 - alpha)
            shape.fill *= max(0.0, 1.0 - 2.0 * alpha)
    elif traced and kind in {"create", "write"}:
        # The trace grows with its source, so only its strength changes.
        shape.visible, shape.stroke, shape.fill = alpha > 0.0, alpha, 0.0
    elif alpha <= 0.0:
        shape.visible, shape.stroke, shape.fill = False, 0.0, 0.0
    else:
        shape.visible, shape.stroke, shape.fill = True, shape.base_stroke, shape.base_fill
        if alpha < 1.0:
            _enter(shape, kind, alpha)


def _enter(shape: Geometry, kind: str, alpha: float) -> None:
    """A block that is partly there: its outline comes first, its fill later."""
    if kind == "motion_draw_border_then_fill":
        if alpha <= 0.5:
            _keep_part(shape, alpha * 2.0)
        shape.fill = shape.base_fill * ((alpha - 0.5) * 2.0) if alpha > 0.5 else 0.0
    elif kind == "grow":
        _scale(shape, max(alpha, 1e-4))
    elif kind == "motion_grow_arrow":
        x, y = shape.paths[0][0] if shape.paths and shape.paths[0] else shape.center()
        factor = max(alpha, 1e-4)
        shape.transform((factor, 0.0, 0.0, factor), (x * (1.0 - factor), y * (1.0 - factor)))
    else:
        _keep_part(shape, alpha)
        shape.fill = shape.base_fill * (max(0.0, (alpha - 0.5) * 2.0) if kind == "create" else max(0.0, (alpha - 0.35) / 0.65))


def _turn_into(shape: Geometry, target: Geometry, kind: str, alpha: float) -> None:
    if alpha >= 1.0:
        if kind in _REPLACERS:
            shape.visible = False
            return
        shape.paths = [list(path) for path in target.paths]
        shape.closed, shape.color, shape.fill, shape.stroke = target.closed, target.color, target.fill, target.stroke
        shape.base_fill, shape.base_stroke = target.fill, target.stroke
        if target.fidelity == "approximate":
            shape.fidelity = "approximate"
    elif alpha > 0.0:
        shape.visible = True
        shape.paths = morph_paths(shape.paths, shape.closed, target.paths, target.closed, alpha)
        shape.closed = False
        shape.color = mix_colors(shape.color, target.color, alpha)
        shape.fill += (target.fill - shape.fill) * alpha
        shape.stroke += (target.stroke - shape.stroke) * alpha
        if kind == "transform_matching_tex" or target.fidelity == "approximate":
            shape.fidelity = "approximate"


def _change(shape: Geometry, kind: str, p: dict[str, Any], alpha: float) -> None:
    """Animations of the look, highlights, and functions applied to every point."""
    if kind == "motion_animate_style":
        shape.color = mix_colors(shape.color, str(p["color"]), alpha)
        shape.fill += (float(p["fill_opacity"]) - shape.fill) * alpha
        shape.base_fill = shape.fill
    elif kind == "indicate":
        pulse = math.sin(math.pi * alpha)
        if pulse > 1e-6:
            x, y = shape.center()
            factor = 1.0 + 0.2 * pulse
            shape.transform((factor, 0.0, 0.0, factor), (x - factor * x, y - factor * y))
            shape.color = mix_colors(shape.color, _HIGHLIGHT_GOLD, pulse)
    elif kind == "circumscribe":
        pulse = math.sin(math.pi * alpha)
        if not (0.0 < alpha < 1.0 and pulse > 1e-6):
            return
        if shape.fill <= 1e-6 and not shape.closed:
            left, bottom, right, top = shape.bounds()
            pad = 0.14
            box = [box_path(left - pad, bottom - pad, right + pad, top + pad)]
            shape.paths = [*shape.paths, *trim_paths(box, True, max(0.0, alpha * 2.0 - 1.0), min(1.0, alpha * 2.0))]
            shape.color = mix_colors(shape.color, _HIGHLIGHT_GOLD, 0.4 * pulse)
        else:
            _scale(shape, 1.0 + 0.08 * pulse)
            shape.color = mix_colors(shape.color, _HIGHLIGHT_GOLD, 0.65 * pulse)
    elif kind == "motion_apply_pointwise_function" and alpha > 0.0:
        x_tree, y_tree = (parse_expression(p[name], {"x", "y"}) for name in ("x_expression", "y_expression"))
        _apply(shape, alpha, lambda x, y: (expression_value(x_tree, {"x": x, "y": y}), expression_value(y_tree, {"x": x, "y": y})))
    elif kind == "motion_apply_complex_function" and alpha > 0.0:
        tree = parse_expression(p["expression"], {"z"})

        def image(x: float, y: float) -> Point:
            w = complex_value(tree, complex(x, y))
            return w.real, w.imag

        _apply(shape, alpha, image)


def _apply(shape: Geometry, alpha: float, function: Callable[[float, float], Point]) -> None:
    def moved(x: float, y: float) -> Point:
        to_x, to_y = function(x, y)
        return x + (to_x - x) * alpha, y + (to_y - y) * alpha

    shape.paths = [[moved(x, y) for x, y in path] for path in subdivide_paths(shape.paths, shape.closed)]
