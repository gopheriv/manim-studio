"""Timeline scheduling, physics easing, control blocks, and 3D camera timing validation."""
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from ..registry import ANALYTIC_PATH_KINDS
from ..schemas import GraphNode, NodeGraph, TimelineEvent
from ..temporal import event_end

REPEATABLE_ANIMATION_KINDS = {"indicate", "wiggle", "flash", "circumscribe"}


def validate_timeline_and_controls(
    graph: NodeGraph,
    timeline: list[TimelineEvent],
    by_id: dict[str, GraphNode],
    definitions: dict[str, dict[str, Any]],
    child_group: dict[str, str],
    issue: Callable[..., None],
) -> None:
    if len({event.id for event in timeline}) != len(timeline):
        issue("timeline.duplicate_id", "Timeline event IDs must be unique.")

    event_by_node: dict[str, list[TimelineEvent]] = {}
    for event in timeline:
        node = by_id.get(event.node_id)
        if node is None:
            issue("timeline.missing_node", "Timeline event references a node that does not exist.", node_id=event.node_id, event_id=event.id)
            continue
        definition = definitions.get(node.id)
        if definition is None:
            continue
        if definition["executionBehavior"] != "animation":
            issue("timeline.not_animation", "Only blocks with animation behavior can be placed on the timeline.", node_id=node.id, event_id=event.id)
        if node.id in child_group:
            issue("timeline.grouped_child", "This action is timed by its animation group. Schedule the group only.", node_id=node.id, event_id=event.id)
        if node.component_id == "animation.move_along_path" and event.easing != "linear":
            path_edge = next((edge for edge in graph.edges if edge.target == node.id and edge.target_handle == "path"), None)
            path_node = by_id.get(path_edge.source) if path_edge else None
            if path_node and definitions.get(path_node.id, {}).get("kind") in ANALYTIC_PATH_KINDS:
                issue(
                    "timeline.physics_easing",
                    "Analytic physics paths use physical time; timeline easing must stay linear to preserve their motion model.",
                    node_id=node.id,
                    event_id=event.id,
                )
        event_by_node.setdefault(node.id, []).append(event)

    for node_id, definition in definitions.items():
        if definition["executionBehavior"] == "animation" and node_id not in event_by_node and node_id not in child_group:
            issue("timeline.missing_event", f"{definition['name']} needs a timeline event.", node_id=node_id)
        if len(event_by_node.get(node_id, [])) > 1:
            issue("timeline.duplicate_event", "An animation node can appear only once on the timeline.", node_id=node_id)

    _validate_controls(graph, definitions, child_group, event_by_node, issue)
    _validate_camera_schedule(timeline, definitions, issue)


def _validate_controls(
    graph: NodeGraph,
    definitions: dict[str, dict[str, Any]],
    child_group: dict[str, str],
    event_by_node: dict[str, list[TimelineEvent]],
    issue: Callable[..., None],
) -> None:
    grouped_animations: dict[str, str] = {}
    repeated_animations: set[str] = set()
    for control_id, definition in definitions.items():
        kind = definition["kind"]
        if kind not in {"control_sequence", "control_parallel", "control_repeat"}:
            continue
        handle = {"control_sequence": "steps", "control_parallel": "animations", "control_repeat": "animation"}[kind]
        sources = [edge.source for edge in graph.edges if edge.target == control_id and edge.target_handle == handle]
        if any(source_id in child_group for source_id in sources):
            issue("control.grouped_child", "Connect the scheduled animation group to this control instead of a child action.", node_id=control_id)
        if len(sources) != len(set(sources)):
            issue("control.duplicate_animation", f"{definition['name']} cannot reference the same animation more than once.", node_id=control_id)

        if kind in {"control_sequence", "control_parallel"}:
            if len(sources) < 2:
                issue("control.minimum_animations", f"{definition['name']} needs at least two connected animation events.", node_id=control_id)
            for source_id in sources:
                source_definition = definitions.get(source_id)
                if source_definition is None or source_definition["executionBehavior"] != "animation":
                    issue("control.invalid_source", f"{definition['name']} accepts scheduled animation or delay nodes only.", node_id=control_id)
                    continue
                previous_group = grouped_animations.get(source_id)
                if previous_group and previous_group != kind:
                    issue("control.conflicting_schedule", "An animation cannot belong to both a Sequence and Parallel control block.", node_id=control_id)
                grouped_animations[source_id] = kind
            source_events = [event_by_node[source_id][0] for source_id in sources if event_by_node.get(source_id)]
            if kind == "control_sequence":
                for previous, current in zip(source_events, source_events[1:]):
                    if Decimal(str(current.start)) < event_end(previous):
                        issue("control.sequence_order", "Sequence inputs must follow their timeline order without overlap.", node_id=control_id)
                        break
            elif source_events and any(item.start != source_events[0].start for item in source_events[1:]):
                issue("control.parallel_start", "All Parallel inputs must share the same timeline start time.", node_id=control_id)
        elif len(sources) == 1:
            source_id = sources[0]
            source_definition = definitions.get(source_id)
            if source_definition is None or source_definition["executionBehavior"] != "animation":
                issue("control.repeat_source", "Repeat can wrap a scheduled animation node only.", node_id=control_id)
            elif source_definition["kind"] not in REPEATABLE_ANIMATION_KINDS:
                issue("control.repeat_unsupported", "Repeat supports transient emphasis animations: Indicate, Wiggle, Flash, and Circumscribe.", node_id=control_id)
            elif source_id in repeated_animations:
                issue("control.repeat_duplicate", "An animation can be wrapped by only one Repeat block.", node_id=control_id)
            else:
                repeated_animations.add(source_id)


def _validate_camera_schedule(
    timeline: list[TimelineEvent],
    definitions: dict[str, dict[str, Any]],
    issue: Callable[..., None],
) -> None:
    events = sorted(timeline, key=lambda item: (item.start, item.id))
    starts: dict[float, list[TimelineEvent]] = {}
    for event in events:
        starts.setdefault(event.start, []).append(event)
    for peers in starts.values():
        kinds = {item.node_id: definitions.get(item.node_id, {}).get("kind") for item in peers}
        moving = [item for item in peers if kinds[item.node_id] in {"camera_move", "camera_ambient_rotation"}]
        orientations = [item for item in peers if kinds[item.node_id] == "camera_set_orientation"]
        if len(orientations) > 1:
            issue("timeline.camera_conflict", "Set the camera orientation only once at a timeline position.", node_id=orientations[1].node_id)
        if len(moving) > 1:
            issue("timeline.camera_conflict", "Schedule only one camera move or ambient rotation at a time.", node_id=moving[1].node_id)
        elif moving and kinds[moving[0].node_id] == "camera_move":
            camera = moving[0]
            immediate = {"camera_set_orientation", "camera_fixed_in_frame", "camera_fixed_orientation", "wait"}
            if any(
                item is not camera
                and kinds[item.node_id] not in immediate
                and (item.duration != camera.duration or item.easing != camera.easing)
                for item in peers
            ):
                issue("timeline.camera_timing", "Animations that play with a camera move must share its duration and easing.", node_id=camera.node_id)
        elif moving and any(item.duration > moving[0].duration for item in peers):
            issue("timeline.camera_timing", "Extend ambient rotation to cover the other events starting at the same time.", node_id=moving[0].node_id)
