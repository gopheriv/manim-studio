"""Scene lowering, topological ordering, initial visibility, and anchor-following analysis."""
from __future__ import annotations

from typing import Any

from ..bindings import source_ids
from ..catalog.animation import ANIMATION_GROUP_KINDS
from ..catalog.emit import FOLLOWING_KINDS
from ..ir import AnimationSceneIR
from ..registry import COMPONENT_BY_ID
from ..schemas import SceneConfig
from .ir_models import INTRODUCER_KINDS, MOVE_KINDS, TARGET_KINDS, AnimationIR, ObjectIR, SceneIR, _input_id, anchor_ports


def _animation_tree(animations: tuple[AnimationIR, ...]):
    stack = list(reversed(animations))
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _initially_visible(leaves: list[AnimationIR]) -> list[str]:
    """Objects added when the scene starts: used by an animation but never introduced or only morphed into."""
    introduced: set[str] = set()
    consumed: set[str] = set()
    first_primary: dict[str, str] = {}
    for animation in leaves:
        if "object" in animation.inputs:
            first_primary.setdefault(_input_id(animation.inputs, "object"), animation.kind)
        if animation.kind in INTRODUCER_KINDS and "object" in animation.inputs:
            introduced.add(_input_id(animation.inputs, "object"))
        if animation.kind in TARGET_KINDS and "target" in animation.inputs:
            consumed.add(_input_id(animation.inputs, "target"))
            first_primary.setdefault(_input_id(animation.inputs, "target"), "@target")
        if animation.kind == "move_along_path" and "path" in animation.inputs:
            consumed.add(_input_id(animation.inputs, "path"))
    used_objects = {
        source
        for animation in leaves
        for value in animation.inputs.values()
        for source in (value if isinstance(value, list) else [value])
    }
    return sorted(
        (used_objects - introduced - consumed)
        | {node_id for node_id, kind in first_primary.items() if kind not in INTRODUCER_KINDS | {"@target"}}
    )


def follow_anchors(scene: SceneIR) -> dict[str, tuple[str, float]]:
    """Objects that follow their anchor until they are first used, mapped to (anchor, time of first use)."""
    timed: list[tuple[AnimationIR, float, float]] = []
    for top in scene.animations:
        end = top.start + top.duration * max(top.repeat_count, 1)
        timed += [(leaf, top.start, end) for leaf in _animation_tree((top,)) if not leaf.children]
    shown_at_start = set(_initially_visible([leaf for leaf, _, _ in timed]))
    first_use: dict[str, float] = {}
    own_move: dict[str, float] = {}
    move_ends: dict[str, list[float]] = {}
    for leaf, start, end in timed:
        for value in leaf.inputs.values():
            for source in (value if isinstance(value, list) else [value]):
                first_use[source] = min(first_use.get(source, start), start)
        if leaf.kind in MOVE_KINDS and "object" in leaf.inputs:
            subject = _input_id(leaf.inputs, "object")
            own_move[subject] = min(own_move.get(subject, start), start)
            move_ends.setdefault(subject, []).append(end)
    followers: dict[str, tuple[str, float]] = {}
    for obj in scene.objects:
        appear = first_use.get(obj.node_id)
        if obj.kind in FOLLOWING_KINDS or appear is None or obj.node_id in shown_at_start:
            continue
        if obj.node_id in own_move and own_move[obj.node_id] <= appear:
            continue
        for port in anchor_ports(obj.component_id):
            anchor = obj.inputs.get(port)
            if isinstance(anchor, str) and any(end <= appear for end in move_ends.get(anchor, ())):
                followers[obj.node_id] = (anchor, appear)
                break
    return followers


def _topological_nodes(ir: AnimationSceneIR) -> list[str]:
    by_id = {node.id: node for node in ir.nodes}
    incoming: dict[str, int] = {node_id: 0 for node_id in by_id}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in by_id}
    for edge in ir.connections:
        incoming[edge.target.node_id] += 1
        outgoing[edge.source.node_id].append(edge.target.node_id)
    for node in ir.nodes:
        for source in sorted(source_ids(node.bindings or {})):
            incoming[node.id] += 1
            outgoing[source].append(node.id)
    ready = sorted(node_id for node_id, count in incoming.items() if count == 0)
    ordered: list[str] = []
    while ready:
        node_id = ready.pop(0)
        ordered.append(node_id)
        for target in sorted(outgoing[node_id]):
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(target)
                ready.sort()
    return ordered


def _lower_scene(ir: AnimationSceneIR, parameters: dict[str, dict[str, Any]]) -> SceneIR:
    by_id = {node.id: node for node in ir.nodes}
    incoming: dict[str, dict[str, str | list[str]]] = {}
    for edge in ir.connections:
        handle, source = edge.target.handle, edge.source.node_id
        target_inputs = incoming.setdefault(edge.target.node_id, {})
        if handle in target_inputs:
            current = target_inputs[handle]
            target_inputs[handle] = (current if isinstance(current, list) else [current]) + [source]
        else:
            target_inputs[handle] = source

    repeat_counts: dict[str, int] = {}
    for node_id, node in by_id.items():
        definition = COMPONENT_BY_ID.get(node.component_id)
        if definition and definition["kind"] == "control_repeat":
            source_id = incoming.get(node_id, {}).get("animation")
            if isinstance(source_id, str):
                repeat_counts[source_id] = parameters[node_id]["count"]

    object_nodes: list[ObjectIR] = []
    animation_nodes: dict[str, AnimationIR] = {}
    scheduled = {entry.node_id: entry for entry in ir.events}
    scene_values = ir.config.model_dump(by_alias=False)
    for node_id in _topological_nodes(ir):
        node = by_id[node_id]
        definition = COMPONENT_BY_ID[node.component_id]
        kind = definition["kind"]
        behavior = node.behavior
        if behavior == "scene":
            values = parameters[node_id]
            if kind == "scene_configure_camera":
                scene_values["frame_width"] = values["frame_width"]
                scene_values["frame_height"] = values["frame_height"]
            elif kind == "scene_set_background":
                scene_values["background"] = values["background"]
            elif kind == "scene_configure_resolution":
                scene_values["pixel_width"] = values["pixel_width"]
                scene_values["pixel_height"] = values["pixel_height"]
            elif kind == "scene_set_frame_rate":
                scene_values["frame_rate"] = values["frame_rate"]
        elif behavior == "animation":
            event = scheduled.get(node_id)
            inputs = incoming.get(node_id, {})
            steps = inputs.get("steps", []) if kind in ANIMATION_GROUP_KINDS else []
            if isinstance(steps, str):
                steps = [steps]
            animation_nodes[node_id] = AnimationIR(
                node_id=node_id,
                kind=kind,
                parameters=parameters[node_id],
                inputs=inputs,
                start=event.start if event else 0.0,
                duration=event.duration if event else 1.0,
                easing=event.easing if event else "linear",
                repeat_count=repeat_counts.get(node_id, 1),
                children=tuple(animation_nodes[child] for child in steps),
                event_id=event.id if event else None,
                property_disjoint=bool(event and event.composition_policy == "property_disjoint"),
            )
        elif behavior == "control":
            continue
        else:
            object_nodes.append(
                ObjectIR(
                    node_id=node_id,
                    component_id=node.component_id,
                    kind=kind,
                    parameters=parameters[node_id],
                    inputs=incoming.get(node_id, {}),
                    placement=node.placement,
                    bindings=dict(node.bindings or {}),
                )
            )
    animations = tuple(sorted((animation_nodes[key] for key in scheduled), key=lambda event: (event.start, event.node_id)))
    validated_scene_config = SceneConfig.model_validate({
        "background": scene_values["background"],
        "quality": scene_values["quality"],
        "frameRate": scene_values["frame_rate"],
        "frameWidth": scene_values["frame_width"],
        "frameHeight": scene_values["frame_height"],
        "pixelWidth": scene_values["pixel_width"],
        "pixelHeight": scene_values["pixel_height"],
    })
    return SceneIR(
        config=validated_scene_config,
        objects=tuple(object_nodes),
        animations=animations,
        scene_class=ir.backend.scene_class,
        project_id=ir.project_id,
        scene_id=ir.scene_id,
    )


def lower_scene(ir: AnimationSceneIR) -> SceneIR:
    """Lower a validated IR; its node parameters are already normalized."""
    return _lower_scene(ir, {node.id: dict(node.parameters) for node in ir.nodes})
