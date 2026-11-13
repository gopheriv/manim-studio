from __future__ import annotations

from typing import Any

from .compiler import _color, _input_id, _num, _var
from .plotting_compiler import _expression


MOTION_INTRODUCERS = {"motion_draw_border_then_fill", "motion_spin_in", "motion_grow_arrow"}
MOTION_TARGETS = {"motion_fade_transform", "motion_transform_from_copy", "motion_transform_matching_shapes", "motion_move_to_target"}


SEQUENCE_PREAMBLE = '''
class _SequenceStep(Animation):
    # Manim starts children in order, but some animation builders copy their
    # targets when constructed. Build each one after its predecessor finishes.
    def __init__(self, reference, factory, run_time):
        super().__init__(reference, run_time=run_time, introducer=True)
        self.factory = factory

    def _setup_scene(self, scene):
        self.scene = scene

    def begin(self):
        self.action = self.factory()
        if self.scene is not None and not self.action.is_introducer():
            if self.action.mobject not in self.scene.get_mobject_family_members():
                self.scene.add(self.action.mobject)
        self.action._setup_scene(self.scene)
        self.action.begin()

    def interpolate(self, alpha):
        self.action.interpolate(alpha)

    def update_mobjects(self, dt):
        self.action.update_mobjects(dt)

    def finish(self):
        self.action.finish()
        self.action.clean_up_from_scene(self.scene)

    def clean_up_from_scene(self, scene):
        # The step must finish removing or replacing objects before the next one.
        pass
'''.strip()


PROPERTY_ANIMATIONS = '''
class _PropertyMove(Animation):
    def __init__(self, mobject, position, relative, **kwargs):
        super().__init__(mobject, suspend_mobject_updating=False, **kwargs)
        self.position = position
        self.relative = relative

    def begin(self):
        self.origin = self.mobject.get_center().copy()
        self.destination = self.origin + self.position if self.relative else self.position
        self.interpolate(0)

    def interpolate(self, alpha):
        self.mobject.move_to(interpolate(self.origin, self.destination, self.rate_func(alpha)))


class _PropertyStyle(Animation):
    def __init__(self, mobject, color, fill_opacity, **kwargs):
        super().__init__(mobject, suspend_mobject_updating=False, **kwargs)
        self.color = color
        self.fill_opacity = fill_opacity

    def begin(self):
        self.original = self.mobject.copy()
        self.styled = self.mobject.copy().set_color(self.color).set_fill(self.color, opacity=self.fill_opacity)
        self.interpolate(0)

    def interpolate(self, alpha):
        progress = self.rate_func(alpha)
        for member, original, styled in zip(self.mobject.get_family(), self.original.get_family(), self.styled.get_family(), strict=True):
            member.interpolate_color(original, styled, progress)
'''.strip()


def motion_expression(kind: str, p: dict[str, Any], inputs: dict[str, str | list[str]], timing: str) -> str:
    obj = _var(_input_id(inputs, "object"))
    if kind == "motion_swap_positions":
        target = _var(_input_id(inputs, "target"))
        return f"Swap({obj}, {target}, path_arc={_num(p['arc_angle'])} * DEGREES, {timing})"
    if kind == "motion_animate_style":
        color = _color(p['color'])
        return (f"Transform({obj}, {obj}.copy().set_color({color}).set_fill({color}, "
                f"opacity={_num(p['fill_opacity'])}), {timing})")
    if kind in MOTION_TARGETS:
        target = _var(_input_id(inputs, "target"))
        if kind == "motion_move_to_target":
            return f"Transform({obj}, {obj}.copy().move_to({target}.get_center()), {timing})"
        name = {"motion_fade_transform": "FadeTransformPieces" if p.get("pieces") else "FadeTransform",
                "motion_transform_from_copy": "TransformFromCopy",
                "motion_transform_matching_shapes": "TransformMatchingShapes"}[kind]
        return f"{name}({obj}, {target}, {timing})"
    if kind == "motion_draw_border_then_fill":
        return f"DrawBorderThenFill({obj}, stroke_width={_num(p['stroke_width'])}, {timing})"
    if kind == "motion_spin_in":
        return f"SpinInFromNothing({obj}, angle={_num(p['angle'])} * DEGREES, {timing})"
    if kind == "motion_shrink_to_center":
        return f"ShrinkToCenter({obj}, {timing})"
    if kind == "motion_grow_arrow":
        return f"GrowArrow({obj}, {timing})"
    if kind == "motion_wave":
        return f"ApplyWave({obj}, amplitude={_num(p['amplitude'])}, ripples={int(p['ripples'])}, {timing})"
    if kind == "motion_focus_on":
        return f"FocusOn({obj}, color={_color(p['color'])}, opacity={_num(p['opacity'])}, {timing})"
    if kind == "motion_show_passing_flash":
        return (f"ShowPassingFlash({obj}.copy().set_stroke({_color(p['color'])}, width=5, opacity=1), "
                f"time_width={_num(p['width'])}, {timing})")
    if kind == "motion_apply_pointwise_function":
        return (f"ApplyPointwiseFunction(lambda _p: (lambda x, y, z: np.array([{_expression(p['x_expression'])}, "
                f"{_expression(p['y_expression'])}, z]))(*_p), {obj}, {timing})")
    if kind == "motion_apply_complex_function":
        return f"ApplyComplexFunction(lambda z: {_expression(p['expression'])}, {obj}, {timing})"
    raise ValueError(f"No motion emitter for '{kind}'.")
