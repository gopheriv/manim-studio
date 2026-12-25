"""Python source generation, source-map emission, and top-level compile entry points."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from ..bindings import LIVE_PREAMBLE, follows_by_itself, live_expression, live_objects, source_ids
from ..catalog.animation_compiler import PROPERTY_ANIMATIONS, SEQUENCE_PREAMBLE
from ..catalog.emit import FOLLOW_PREAMBLE, FOLLOWING_KINDS
from ..catalog.physics_compiler import PHYSICS_PREAMBLE
from ..catalog.plotting_compiler import TANGENT_PREAMBLE
from ..catalog.reactive_compiler import REACTIVE_PREAMBLE
from ..ir import AnimationSceneIR, IRAnalysis, migrate_editor_scene, validate_imported_ir
from ..placement import PLACE_PREAMBLE, placed_expression
from ..render_identity import compiler_version
from ..schemas import (
    CompileResult,
    NodeGraph,
    Placement2D,
    SceneConfig,
    SourceMapEntry,
    TimelineEvent,
    ValidationIssue,
    preset_pixel_dimensions,
)
from ..telemetry import stage
from ..temporal import event_end, is_3d_camera_kind, timeline_windows
from .analysis import _animation_tree, _initially_visible, _lower_scene, follow_anchors
from .emitters import (
    _animation_expression,
    _camera_parameters,
    _needs_timed_group,
    _object_expression,
    _timed_branch,
)
from .ir_models import EASING_RATE_FUNCTIONS, AnimationIR, ObjectIR, SceneIR, _color, _input_id, _num, _var


def _ids(inputs: dict[str, str | list[str]]) -> set[str]:
    return {source for value in inputs.values() for source in (value if isinstance(value, list) else [value])}


def _input_ids(obj: ObjectIR) -> set[str]:
    return _ids(obj.inputs)


def _animation_inputs(animation: AnimationIR) -> set[str]:
    return _ids(animation.inputs)


def _generate_code(ir: SceneIR) -> tuple[str, list[SourceMapEntry]]:
    three_d_view = any(obj.kind.startswith("three_d_") for obj in ir.objects) or any(
        is_3d_camera_kind(animation.kind) for animation in ir.animations
    )
    scene_base = ir.scene_class
    lines = [
        "from manim import *",
        "import numpy as np",
        "",
        f"config.frame_rate = {ir.config.frame_rate}",
        f"config.frame_width = {_num(ir.config.frame_width)}",
        f"config.frame_height = {_num(ir.config.frame_height)}",
        "",
        f"class GeneratedScene({scene_base}):",
        "    def construct(self):",
        f"        self.camera.background_color = {_color(ir.config.background)}",
    ]
    if ir.config.pixel_width is not None and ir.config.pixel_height is not None:
        lines.insert(6, f"config.pixel_width = {ir.config.pixel_width}")
        lines.insert(7, f"config.pixel_height = {ir.config.pixel_height}")
    kinds = {obj.kind for obj in ir.objects}
    followers = follow_anchors(ir)
    live = live_objects((obj.node_id for obj in ir.objects if obj.bindings),
                        {obj.node_id: _input_ids(obj) for obj in ir.objects if not follows_by_itself(obj.component_id)})
    for needed, preamble in (
        (any(kind.startswith("binding_") for kind in kinds), REACTIVE_PREAMBLE),
        (any(kind.startswith("mechanics_") for kind in kinds), PHYSICS_PREAMBLE),
        ("plot_tangent_at_x" in kinds, TANGENT_PREAMBLE),
        (bool(kinds & FOLLOWING_KINDS) or bool(followers), FOLLOW_PREAMBLE),
        (any(obj.placement is not None for obj in ir.objects), PLACE_PREAMBLE),
        (bool(live), LIVE_PREAMBLE),
    ):
        if needed:
            before_class = next(index for index, line in enumerate(lines) if line.startswith("class GeneratedScene"))
            lines[before_class:before_class] = [*preamble.splitlines(), "", ""]
    all_animations = tuple(_animation_tree(ir.animations))
    event_groups = timeline_windows(ir.animations)
    if any(_needs_timed_group(group) for group in event_groups) or any(
        animation.kind == "animation_succession" for animation in all_animations
    ):
        before_class = next(index for index, line in enumerate(lines) if line.startswith("class GeneratedScene"))
        lines[before_class:before_class] = [*SEQUENCE_PREAMBLE.splitlines(), "", ""]
    if any(animation.property_disjoint for animation in ir.animations):
        before_class = next(index for index, line in enumerate(lines) if line.startswith("class GeneratedScene"))
        lines[before_class:before_class] = [*PROPERTY_ANIMATIONS.splitlines(), "", ""]
    if three_d_view:
        lines.append("        self.set_camera_orientation(phi=65 * DEGREES, theta=-45 * DEGREES)")
    source_map: list[SourceMapEntry] = []

    def mark(item: AnimationIR | ObjectIR, line: int, event_id: str | None = None) -> None:
        source_map.append(
            SourceMapEntry(
                startLine=line,
                endLine=line,
                nodeId=item.node_id,
                eventId=event_id,
                projectId=ir.project_id,
                sceneId=ir.scene_id,
                operation=item.kind,
                parameters=tuple(sorted(key for key in item.parameters if not key.startswith("__"))),
            )
        )

    def mark_animation(item: AnimationIR) -> None:
        for child in _animation_tree((item,)):
            mark(child, len(lines), child.event_id or item.event_id)

    object_map = {obj.node_id: obj for obj in ir.objects}
    for obj in ir.objects:
        def finish(code: str, placement: Placement2D | None = obj.placement) -> str:
            return code if placement is None else placed_expression(code, placement)

        if obj.node_id in live:
            expression = live_expression(obj, _var, finish, source_ids(obj.bindings) | (_input_ids(obj) & live))
        else:
            expression = finish(_object_expression(obj, obj.inputs))
        if obj.node_id in followers and obj.node_id not in live:
            expression = f"_follow_until_shown({expression}, {_var(followers[obj.node_id][0])})"
        lines.append(f"        {_var(obj.node_id)} = {expression}")
        mark(obj, len(lines))

    initially_visible = _initially_visible([animation for animation in all_animations if not animation.children])
    if initially_visible:
        lines.append(f"        self.add({', '.join(_var(node_id) for node_id in initially_visible)})")

    caught_up = set(initially_visible)
    order = {obj.node_id: index for index, obj in enumerate(ir.objects)}
    current_time = 0.0
    for group in event_groups:
        start = group[0].start
        if start > current_time:
            lines.append(f"        self.wait({_num(start - current_time)})")
        # Until it is shown nothing updates a block, so one that follows others catches up right before it appears.
        for node_id in sorted(live - caught_up, key=order.__getitem__):
            if any(node_id in _animation_inputs(animation) for animation in _animation_tree(tuple(group))):
                caught_up.add(node_id)
                if start > 0:
                    lines.append(f"        {_var(node_id)}.update()")
        if _needs_timed_group(group):
            end = max(event_end(event) for event in group)
            lines.append("        self.play(AnimationGroup(")
            for event in group:
                lines.append(f"            {_timed_branch(event, Decimal(str(start)), end, object_map)},")
                mark_animation(event)
            lines.append("            lag_ratio=0,")
            lines.append("        ))")
            current_time = float(end)
            continue
        play_items: list[tuple[AnimationIR, str]] = []
        play_durations: list[float] = []
        camera_move: AnimationIR | None = None
        ambient_rotation: AnimationIR | None = None
        for animation in group:
            if animation.kind == "camera_set_orientation":
                lines.append(f"        self.set_camera_orientation({_camera_parameters(animation.parameters)})")
                mark_animation(animation)
                continue
            if animation.kind == "camera_move":
                camera_move = animation
                continue
            if animation.kind == "camera_ambient_rotation":
                ambient_rotation = animation
                continue
            if animation.kind in {"camera_fixed_in_frame", "camera_fixed_orientation"}:
                method = "add_fixed_in_frame_mobjects" if animation.kind == "camera_fixed_in_frame" else "add_fixed_orientation_mobjects"
                lines.append(f"        self.{method}({_var(_input_id(animation.inputs, 'object'))})")
                mark_animation(animation)
                continue
            expression = _animation_expression(animation, object_map)
            if expression is not None:
                play_items.append((animation, expression))
                play_durations.append(animation.duration)
        if ambient_rotation:
            p = ambient_rotation.parameters
            lines.append(f"        self.begin_ambient_camera_rotation(rate={_num(p['degrees_per_second'])} * DEGREES, about={p['axis']!r})")
            mark_animation(ambient_rotation)
        if camera_move:
            added = f", added_anims=[{', '.join(expression for _, expression in play_items)}]" if play_items else ""
            rate = EASING_RATE_FUNCTIONS[camera_move.easing]
            lines.append(
                f"        self.move_camera({_camera_parameters(camera_move.parameters)}{added}, "
                f"run_time={_num(camera_move.duration)}, rate_func={rate})"
            )
            mark_animation(camera_move)
            for item, _ in play_items:
                mark_animation(item)
            play_durations.append(camera_move.duration)
        elif play_items:
            if len(play_items) == 1:
                item, expression = play_items[0]
                lines.append(f"        self.play({expression})")
                mark_animation(item)
            else:
                lines.append("        self.play(AnimationGroup(")
                for item, expression in play_items:
                    lines.append(f"            {expression},")
                    mark_animation(item)
                lines.append("            lag_ratio=0,")
                lines.append("        ))")
        remaining = max(event.duration for event in group) - max(play_durations, default=0)
        if remaining > 0:
            lines.append(f"        self.wait({_num(remaining)})")
            for item in group:
                if item.kind == "wait":
                    mark_animation(item)
        if ambient_rotation:
            lines.append(f"        self.stop_ambient_camera_rotation(about={ambient_rotation.parameters['axis']!r})")
        current_time = max(current_time, max(event.start + event.duration for event in group))
    if not ir.animations:
        lines.append("        self.wait(0.2)")
    return "\n".join(lines) + "\n", source_map


def compile_analysis(analysis: IRAnalysis, *, production_export: bool = False) -> CompileResult:
    findings = analysis.validation.math_findings
    if analysis.ir is None:
        return CompileResult(valid=False, issues=analysis.validation.issues, mathFindings=findings)
    with stage("compilation") as observation:
        try:
            lowered = _lower_scene(analysis.ir, analysis.validation.parameters)
            if production_export:
                width, height = preset_pixel_dimensions("production")
                lowered = replace(
                    lowered,
                    config=lowered.config.model_copy(update={"quality": "production", "pixel_width": width, "pixel_height": height}),
                )
            code, source_map = _generate_code(lowered)
        except (KeyError, ValueError, SyntaxError) as error:
            observation.update(outcome="invalid", error_type=type(error).__name__)
            return CompileResult(
                valid=False,
                issues=[ValidationIssue(code="compiler.unsupported", message=str(error))],
                mathFindings=findings,
            )
        return CompileResult(
            valid=True,
            code=code,
            issues=[],
            sourceMap=source_map,
            mathFindings=findings,
            irDigest=analysis.ir.digest(),
            compilerVersion=compiler_version(),
            renderProfile=lowered.config,
        )


def compile_ir(ir: AnimationSceneIR) -> CompileResult:
    return compile_analysis(validate_imported_ir(ir))


def compile_graph(
    graph: NodeGraph,
    timeline: list[TimelineEvent],
    config: SceneConfig,
    *,
    project_id: str | None = None,
    scene_id: str | None = None,
) -> CompileResult:
    return compile_analysis(migrate_editor_scene(graph, timeline, config, project_id=project_id, scene_id=scene_id))
