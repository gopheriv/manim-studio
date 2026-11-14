from __future__ import annotations

from typing import Any

from .builders import _node, _p, _port

ANIMATION_GROUP_KINDS = {"animation_group", "animation_succession", "animation_lagged_start"}
_STEPS = [_port("steps", "Animations · in wire order", "animation", required=True, multiple=True,
                requires_capabilities=["groupable_animation"])]
_OBJECT = [_port("object", "Object", "mobject", required=True)]
_TARGET = [*_OBJECT, _port("target", "Target Object", "mobject", required=True)]


def _action(id: str, name: str, description: str, tags: list[str], subcategory: str,
            parameters: dict[str, Any] | None = None, inputs: list[dict[str, Any]] = _OBJECT,
            kind: str | None = None) -> dict[str, Any]:
    return _node(f"animation.{id}", name, "Animation", description, kind or f"motion_{id}", parameters,
                 inputs=inputs, outputs=[_port("animation", "Animation", "animation")],
                 tags=tags, subcategory=subcategory, execution_behavior="animation")


ANIMATION_COMPONENTS = [
    _action("animation_group", "Animation Group", "Play distinct connected actions together in one timeline event. Children share the group duration.",
            ["play together", "parallel group", "simultaneous", "single timeline event"], "Sequencing", inputs=_STEPS, kind="animation_group"),
    _action("succession", "Succession", "Play the connected actions one after another in wire order, sharing one timeline event equally.",
            ["play in order", "ordered steps", "one after another", "one timeline event"], "Sequencing", inputs=_STEPS, kind="animation_succession"),
    _action("lagged_start", "Lagged Start", "Start each connected action partway into the previous one, in wire order. The group owns the timeline event.",
            ["staggered animation", "cascade", "overlap", "lag ratio"], "Sequencing",
            {"lag_ratio": _p("number", 0.4, min=0.05, max=0.95)}, _STEPS, "animation_lagged_start"),
    _action("draw_border_then_fill", "Draw Border Then Fill", "Draw the outline first, then reveal the object's configured fill.",
            ["outline", "fill reveal", "draw border"], "Reveals", {"stroke_width": _p("number", 3, min=0.5, max=16)}),
    _action("spin_in", "Spin In From Nothing", "Rotate an object as it grows into view.", ["rotate reveal", "spin", "grow"], "Reveals",
            {"angle": _p("number", 180, min=-720, max=720)}),
    _action("shrink_to_center", "Shrink to Center", "Scale an object into its center and remove it from the scene.",
            ["collapse", "scale out", "disappear"], "Reveals"),
    _action("grow_arrow", "Grow Arrow", "Extend a straight arrow from tail to tip without moving the tail.",
            ["draw vector", "tail to tip", "direction reveal"], "Reveals",
            inputs=[_port("object", "Straight Arrow", "mobject", required=True, requires_capabilities=["straight_arrow"])]),
    _action("wave", "Apply Wave", "Pass a temporary ripple through the points of an object.", ["ripple", "deform", "wave emphasis"], "Emphasis",
            {"amplitude": _p("number", 0.3, min=0.05, max=2), "ripples": _p("integer", 2, min=1, max=8)}),
    _action("focus_on", "Focus On", "Collapse a translucent spotlight onto the connected object.",
            ["attention", "spotlight", "focus point"], "Emphasis", {"color": _p("color", "#f1c27d"), "opacity": _p("number", 0.35, min=0.05, max=1)}),
    _action("show_passing_flash", "Show Passing Flash", "Sweep a short, contrasting highlight along a copy of the connected outline.",
            ["trace outline", "running highlight", "flash along curve"], "Emphasis",
            {"color": _p("color", "#f1c27d"), "width": _p("number", 0.25, min=0.05, max=0.9)}),
    _action("apply_pointwise_function", "Apply Pointwise Function", "Warp the points of a shape using bounded expressions in x and y.",
            ["nonlinear map", "warp plane", "pointwise mapping"], "Transforms",
            {"x_expression": _p("expression2d", "x + 0.25*y**2"), "y_expression": _p("expression2d", "y")}),
    _action("apply_complex_function", "Apply Complex Function", "Treat the plane as complex coordinates and animate a map such as z squared.",
            ["complex mapping", "z squared", "complex plane"], "Transforms", {"expression": _p("expression_z", "z**2")}),
    _action("fade_transform", "Fade Transform", "Crossfade while morphing to a target. The pieces option fades corresponding subobjects separately.",
            ["crossfade morph", "fade transform pieces", "transition"], "Transforms", {"pieces": _p("boolean", False)}, _TARGET),
    _action("transform_from_copy", "Transform From Copy", "Morph a copy into the target while leaving the original visible.",
            ["keep original", "clone and morph", "copy to target"], "Transforms", inputs=_TARGET),
    _action("transform_matching_shapes", "Transform Matching Shapes", "Morph between groups by matching identical shapes and fading unmatched pieces.",
            ["morph shapes", "match identical parts", "matching subobjects"], "Transforms", inputs=_TARGET),
    _action("move_to_target", "Move to Connected Target", "Move the object to the connected target's center while preserving the object's shape.",
            ["align centers", "move to another object", "position target"], "Transforms", inputs=_TARGET),
    _action("swap_positions", "Swap Positions", "Exchange the centers of two objects along arcs while keeping their identities.",
            ["exchange positions", "swap places", "trade places"], "Transforms",
            {"arc_angle": _p("number", 90, min=-180, max=180)}, _TARGET),
    _action("animate_style", "Animate Style", "Interpolate the outline color and fill color and opacity over a timeline event.",
            ["animate color", "change fill", "interpolate opacity"], "Transforms",
            {"color": _p("color", "#f1c27d"), "fill_opacity": _p("number", 0.65, min=0, max=1)}),
]


ANIMATION_MANIM_SYMBOLS = {
    f"animation.{name}": symbols for name, symbols in {
        "animation_group": ("AnimationGroup",), "succession": ("Succession",), "lagged_start": ("LaggedStart",),
        "draw_border_then_fill": ("DrawBorderThenFill",), "spin_in": ("SpinInFromNothing",),
        "shrink_to_center": ("ShrinkToCenter",), "grow_arrow": ("GrowArrow",), "wave": ("ApplyWave",),
        "focus_on": ("FocusOn",), "show_passing_flash": ("ShowPassingFlash",),
        "apply_pointwise_function": ("ApplyPointwiseFunction",), "apply_complex_function": ("ApplyComplexFunction",),
        "fade_transform": ("FadeTransform", "FadeTransformPieces"), "transform_from_copy": ("TransformFromCopy",),
        "transform_matching_shapes": ("TransformMatchingShapes",), "move_to_target": ("Transform", "Mobject.move_to"),
        "swap_positions": ("Swap",), "animate_style": ("Transform", "VMobject.set_fill"),
    }.items()
}

ANIMATION_TAGGED_FILES = {
    symbol: f"manim/animation/{file}.py"
    for file, symbols in {
        "composition": ("AnimationGroup", "Succession", "LaggedStart"), "creation": ("DrawBorderThenFill",),
        "growing": ("SpinInFromNothing", "GrowArrow"),
        "transform": ("Transform", "ApplyPointwiseFunction", "ApplyComplexFunction", "TransformFromCopy",
                      "ShrinkToCenter", "Swap", "FadeTransform", "FadeTransformPieces"),
        "transform_matching_parts": ("TransformMatchingShapes",), "indication": ("ApplyWave", "FocusOn", "ShowPassingFlash"),
    }.items() for symbol in symbols
}

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
ANIMATION_PRESENTATION: dict[str, dict] = {
    "animation.spin_in": {"parameters": {"angle": {"label": "Spin", "help": "Total rotation while the object grows in.", "unit": "°", "widget": "number", "group": "Options"}}},
    "animation.wave": {"parameters": {"amplitude": {"help": "Height of the ripple.", "unit": "units", "group": "Options"}}},
    "animation.show_passing_flash": {"parameters": {
        "width": {"label": "Flash length", "help": "Fraction of the outline that is lit at any moment.", "unit": None, "widget": "slider", "group": "Options"}}},
    "animation.animate_style": {"parameters": {"color": {"help": "Color the outline and fill change to."}}},
}
