"""Analyze scheduled resource use without relying on the Manim emitter."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol, TypeVar

from .catalog.animation import ANIMATION_GROUP_KINDS
from .schemas import TimelineEvent, ValidationIssue

INTRODUCERS = {"create", "write", "fade_in", "grow", "camera_fixed_in_frame", "camera_fixed_orientation",
               "motion_draw_border_then_fill", "motion_spin_in", "motion_grow_arrow"}
REMOVERS = {"fade_out", "uncreate", "motion_shrink_to_center"}
REPLACERS = {"replacement_transform", "transform_matching_tex", "motion_fade_transform", "motion_transform_matching_shapes"}
TARGET_INTRODUCERS = REPLACERS | {"motion_transform_from_copy"}
POSITION_ACTIONS = {"shift", "move_to"}
STYLE_ACTION = "motion_animate_style"
COMPOSABLE_SHAPES = {"circle", "square", "rectangle", "triangle", "polygon", "dot", "ellipse", "regular_polygon"}
LIVE_INPUT_KINDS = {"point_on_graph", "reactive_secant", "mechanics_pendulum", "mechanics_spring_mass_diagram"}
THREE_D_CAMERA_KINDS = frozenset({
    "camera_set_orientation",
    "camera_move",
    "camera_ambient_rotation",
    "camera_fixed_in_frame",
    "camera_fixed_orientation",
})
FIXED_OVERLAY_CAMERA_KINDS = frozenset({"camera_fixed_in_frame", "camera_fixed_orientation"})
MOVING_CAMERA_2D_KINDS = frozenset({
    "camera_2d_move",
    "camera_2d_zoom",
    "camera_2d_frame",
    "camera_frame_move",
    "camera_frame_zoom",
    "camera_pan",
    "camera_zoom",
})


def is_3d_camera_kind(kind: str) -> bool:
    return kind in THREE_D_CAMERA_KINDS


def is_2d_camera_kind(kind: str) -> bool:
    return kind in MOVING_CAMERA_2D_KINDS or (
        kind.startswith(("camera_2d_", "camera_frame_")) and kind not in THREE_D_CAMERA_KINDS
    )


@dataclass(frozen=True, order=True)
class Resource:
    node_id: str
    property: str = "all"

    def conflicts_with(self, other: Resource) -> bool:
        properties = (self.property, other.property)
        return self.node_id == other.node_id and "sample" not in properties and (
            self.property == other.property or "all" in properties
        )


@dataclass(frozen=True)
class EventAccess:
    reads: frozenset[Resource] = frozenset()
    writes: frozenset[Resource] = frozenset()


@dataclass
class TemporalAnalysis:
    access: dict[str, EventAccess]
    composed: set[str]
    issues: list[ValidationIssue]


class Timed(Protocol):
    @property
    def start(self) -> float: ...

    @property
    def duration(self) -> float: ...


T = TypeVar("T", bound=Timed)


def event_end(event: Timed) -> Decimal:
    return Decimal(str(event.start)) + Decimal(str(event.duration))


def stable_event_ids(timeline: list[TimelineEvent]) -> dict[str, str]:
    ids = {event.node_id: event.id for event in timeline if "id" in event.model_fields_set}
    assigned = set(ids.values())
    for event in sorted(timeline, key=lambda item: item.node_id):
        if event.node_id not in ids:
            candidate = f"event:{event.node_id}"
            while candidate in assigned:
                candidate += ":"
            assigned.add(candidate)
            ids[event.node_id] = candidate
    return ids


def timeline_windows(events: Iterable[T]) -> list[list[T]]:
    """Partition chronological events into connected half-open intervals."""
    windows: list[list[T]] = []
    end = Decimal(0)
    for event in sorted(events, key=lambda item: item.start):
        if windows and Decimal(str(event.start)) < end:
            windows[-1].append(event)
            end = max(end, event_end(event))
        else:
            windows.append([event])
            end = event_end(event)
    return windows


def analyze_timeline(definitions: dict[str, dict[str, Any]], incoming: dict[tuple[str, str], list[str]],
                     timeline: list[TimelineEvent]) -> TemporalAnalysis:
    analysis = TemporalAnalysis(access={}, composed=set(), issues=[])
    kinds = {node_id: definition["kind"] for node_id, definition in definitions.items()}
    dependencies: dict[str, set[str]] = {}
    for (target, _), sources in incoming.items():
        dependencies.setdefault(target, set()).update(sources)

    def closure(node_id: str, expand: Callable[[str], Iterable[str]]) -> set[str]:
        seen: set[str] = set()
        pending = [node_id]
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                pending.extend(expand(current))
        return seen

    def members(node_id: str) -> set[str]:
        # The baseline group block keeps the original mobjects as submobjects.
        return closure(node_id, lambda current: dependencies.get(current, ()) if kinds.get(current) == "group" else ())

    def live_sources(node_id: str) -> set[str]:
        return closure(node_id, lambda current: dependencies.get(current, ())
                       if kinds.get(current, "").startswith("binding_") or kinds.get(current) in LIVE_INPUT_KINDS else ()) - {node_id}

    def leaves(node_id: str) -> set[str]:
        return {item for item in closure(node_id, lambda current: incoming.get((current, "steps"), ()))
                if kinds.get(item) not in ANIMATION_GROUP_KINDS}

    def ports(node_id: str, handle: str) -> list[str]:
        return incoming.get((node_id, handle), [])

    def access(node_id: str) -> EventAccess:
        reads: set[Resource] = set()
        writes: set[Resource] = set()
        for leaf in leaves(node_id):
            kind = kinds[leaf]
            if is_3d_camera_kind(kind):
                writes.add(Resource("@camera"))
            elif is_2d_camera_kind(kind):
                writes.add(Resource("@camera_2d"))
            for obj in ports(leaf, "object"):
                prop = "all"
                if kinds.get(obj) in COMPOSABLE_SHAPES:
                    if kind in POSITION_ACTIONS:
                        prop = "position"
                    elif kind == STYLE_ACTION:
                        prop = "style"
                writes.update(Resource(member, prop) for member in members(obj))
                # Updaters such as a traced path intentionally observe a source
                # while it animates. This is a live sample, not a snapshot read.
                reads.update(Resource(source, "sample") for source in live_sources(obj))
            for obj in ports(leaf, "tracker"):
                writes.add(Resource(obj, "value"))
            for obj in ports(leaf, "path") + ports(leaf, "target"):
                resources = members(obj) | live_sources(obj)
                if kind in TARGET_INTRODUCERS or kind == "motion_swap_positions":
                    writes.update(Resource(source) for source in resources)
                else:
                    reads.update(Resource(source) for source in resources)
        return EventAccess(frozenset(reads), frozenset(writes))

    events = sorted((item for item in timeline if item.node_id in kinds), key=lambda item: (item.start, item.node_id))
    event_ids = stable_event_ids(events)
    analysis.access.update((event.node_id, access(event.node_id)) for event in events)

    def report(code: str, message: str, event: TimelineEvent, *, other: TimelineEvent | None = None,
               resource: Resource | None = None, resolution: str) -> None:
        start, end = Decimal(str(event.start)), event_end(event)
        if other is not None:
            start, end = max(start, Decimal(str(other.start))), min(end, event_end(other))
        analysis.issues.append(ValidationIssue(code=code, message=message, nodeId=event.node_id,
            eventId=event_ids[event.node_id], relatedEventId=event_ids[other.node_id] if other else None,
            targetId=resource.node_id if resource else None,
            property=resource.property if resource else None, start=float(start), end=float(end), resolution=resolution))

    for window in timeline_windows(events):
        if window[0].start != window[-1].start:
            for item in window:
                if is_3d_camera_kind(kinds[item.node_id]):
                    report("timeline.camera_overlap", "A camera action needs a common start with the actions it plays alongside.",
                           item, resolution="Align the starts or move the camera event outside this overlap.")
        for index, earlier in enumerate(window):
            left = analysis.access[earlier.node_id]
            for later in window[index + 1:]:
                if Decimal(str(later.start)) >= event_end(earlier):
                    break
                right = analysis.access[later.node_id]
                pairs = ((left.writes, right.writes | right.reads), (right.writes, left.reads))
                conflict = next((a for writers, others in pairs for a in sorted(writers) for b in sorted(others)
                                 if a.node_id != "@camera" and a.conflicts_with(b)), None)
                if conflict:
                    report("timeline.resource_conflict", f"These events overlap on {conflict.node_id}.{conflict.property}.",
                           later, other=earlier, resource=conflict,
                           resolution="Sequence these events or animate different objects.")
                    continue
                # Camera controls have their own timing rules. A shared start
                # can establish orientation before a move begins.
                shared_targets = ({item.node_id for item in left.writes} & {item.node_id for item in right.writes}) - {"@camera"}
                if shared_targets:
                    # Grouped animations use their native mutating methods. A
                    # composable pair needs two explicit top-level actions.
                    if {kinds[earlier.node_id], kinds[later.node_id]} in ({"shift", STYLE_ACTION}, {"move_to", STYLE_ACTION}):
                        analysis.composed.update((earlier.node_id, later.node_id))
                    else:
                        report("timeline.composition_unsupported", "This overlap shares an object without a supported composition rule.",
                               later, other=earlier, resolution="Schedule these actions in sequence.")
        if any(item.node_id in analysis.composed for item in window):
            for item in window:
                if is_3d_camera_kind(kinds[item.node_id]):
                    report("timeline.camera_composition", "A camera action cannot share this property composition.",
                           item, resolution="Move the camera event outside the combined style and motion events.")

    # Constructors run before playback. Objects with a planned introduction
    # or replacement target become visible on that event, not at scene start.
    introductions: set[str] = set()
    first_primary: dict[str, str] = {}
    for event in events:
        kind = kinds[event.node_id]
        for obj in ports(event.node_id, "object"):
            first_primary.setdefault(obj, kind)
        if kind in INTRODUCERS:
            introductions.update(ports(event.node_id, "object"))
        if kind in TARGET_INTRODUCERS:
            introductions.update(ports(event.node_id, "target"))
            for obj in ports(event.node_id, "target"):
                first_primary.setdefault(obj, "@introduced_target")
    unavailable = {node_id: None for node_id in introductions
                   if first_primary.get(node_id) in INTRODUCERS | {"@introduced_target"}}
    pending: list[tuple[Decimal, bool, str, TimelineEvent]] = []
    for event in events:
        start = Decimal(str(event.start))
        remaining = []
        for end, visible, obj, origin in sorted(pending, key=lambda entry: entry[0]):
            if end > start:
                remaining.append((end, visible, obj, origin))
            elif visible:
                unavailable.pop(obj, None)
            else:
                unavailable[obj] = origin
        pending = remaining
        kind = kinds[event.node_id]
        primary = ports(event.node_id, "object")
        if kind not in INTRODUCERS and kind not in ANIMATION_GROUP_KINDS:
            for obj in primary:
                if obj in unavailable:
                    origin = unavailable[obj]
                    report("timeline.object_unavailable", f"'{obj}' is not visible when this event starts.",
                           event, resource=Resource(obj, "visibility"),
                           resolution="Introduce the object again before this event." if origin else "Finish introducing the object before this event.")
        if kind in INTRODUCERS:
            pending.extend((event_end(event), True, obj, event) for obj in primary)
        if kind in REMOVERS or kind in REPLACERS:
            pending.extend((event_end(event), False, obj, event) for obj in primary)
        if kind in TARGET_INTRODUCERS:
            pending.extend((event_end(event), True, obj, event) for obj in ports(event.node_id, "target"))
    return analysis
