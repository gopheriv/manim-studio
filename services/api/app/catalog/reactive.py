from __future__ import annotations

from typing import Any

from .builders import _node, _p, _port


def _tracker(handle: str = "tracker", label: str = "Scalar Tracker", *, required: bool = True) -> dict[str, Any]:
    return _port(handle, label, "tracker", required=required)


def _point(handle: str, label: str) -> dict[str, Any]:
    return _port(handle, label, "mobject", required=True)


_AXES = _port("axes", "2D Axes", "mobject", required=True, requires_capabilities=["two_dimensional_axes"])
_OPTIONAL_AXES = {**_AXES, "required": False}
_TWO_POINTS = [_point("first", "First Point or Object"), _point("second", "Second Point or Object")]
_COLOR = _p("color", "#58a6ff")
_WARM = _p("color", "#f1c27d")
_POINT_RADIUS = _p("number", 0.14, min=0.04, max=0.55)
_PRECISION = _p("integer", 2, min=0, max=4)
_TEXT_STYLE = {"color": _WARM, "precision": _PRECISION, "font_size": _p("integer", 26, min=12, max=60)}
_X_RANGE = {"x_min": _p("number", -2, min=-8, max=8), "x_max": _p("number", 2, min=-8, max=8)}
_CURVE_AREA = {"expression": _p("expression", "0.35*x**2 + 0.5"), **_X_RANGE,
               "color": _COLOR, "opacity": _p("number", 0.55, min=0.05, max=1)}


def _binding(id: str, name: str, description: str, parameters: dict[str, Any], inputs: list[dict[str, Any]],
             tags: list[str], subcategory: str = "Reactive Geometry") -> dict[str, Any]:
    return _node(f"reactive.{id}", name, "Trackers", description, f"binding_{id}", parameters, inputs=inputs,
                 tags=[*tags, "live", "reactive"], subcategory=subcategory)


REACTIVE_COMPONENTS = [
    _binding("angle_marker", "Live Angle Marker", "Mark the smaller angle at a vertex as its two reference points move.",
             {"radius": _p("number", 0.42, min=0.1, max=2), "color": _WARM},
             [_point("vertex", "Angle Vertex"), *_TWO_POINTS], ["moving rays", "measure angle", "angle arc"]),
    _binding("area_under_curve", "Reactive Area Under Curve", "Shade the area from a fixed left bound to the tracked right bound, clamped to the chosen domain.",
             _CURVE_AREA, [_AXES, _tracker()], ["accumulated area", "integral", "moving bound"], "Reactive Calculus"),
    _binding("coordinate_label", "Live Coordinates", "Attach a changing (x, y) readout to a moving point using the connected axes' scale.",
             _TEXT_STYLE, [_AXES, _point("point", "Moving Point")], ["coordinates", "coordinate readout", "label moving point"], "Live Readouts"),
    _binding("decimal_readout", "Tracker Readout", "Display the current tracker value with editable precision and position.",
             {**_TEXT_STYLE, "position": _p("vector", [3.7, 2.1], min_value=-8, max_value=8)}, [_tracker()],
             ["live number", "changing digits", "decimal readout", "display scalar"], "Live Readouts"),
    _binding("distance_segment", "Live Distance Segment", "Connect two moving objects and label the distance between their centers in scene units.",
             _TEXT_STYLE, _TWO_POINTS, ["distance between points", "measure length", "ruler"], "Live Readouts"),
    _binding("function_curve", "Tracker Parameter Curve", "Redraw f(x, t) on the axes as the parameter tracker t changes.",
             {"expression": _p("expression_xt", "0.3*x**2 + t"), **_X_RANGE, "color": _COLOR}, [_AXES, _tracker()],
             ["family of functions", "curve parameter", "changing function"], "Reactive Calculus"),
    _binding("orbit_path", "Reactive Orbit Arc", "Sweep a circular arc from a fixed start to the tracked angle in radians, up to one revolution.",
             {"center": _p("vector", [0, 0], min_value=-7, max_value=7), "radius": _p("number", 1.6, min=0.1, max=6),
              "start_angle": _p("number", 0, min=-6.3, max=6.3), "color": _WARM}, [_tracker()],
             ["orbit sweep", "angular displacement", "radians"], "Motion Paths"),
    _binding("parametric_point", "Tracked Parametric Point", "Move a point using x(t) and y(t). Connect axes to use their coordinate scale.",
             {"x_expression": _p("expression_t", "2*cos(t)"), "y_expression": _p("expression_t", "sin(t)"),
              "radius": _POINT_RADIUS, "color": _WARM}, [_tracker(), _OPTIONAL_AXES],
             ["parametric motion", "moving point", "ellipse path"], "Motion Paths"),
    _binding("redraw_arrow", "Arrow Between Moving Objects", "Keep a directional arrow connected from one moving center to another.",
             {"color": _COLOR}, [_point("first", "Arrow Start"), _point("second", "Arrow End")],
             ["moving arrow", "live endpoints", "arrow follows objects"]),
    _binding("redraw_circle", "Tracker Radius Circle", "Use the absolute tracker value as a circle's radius, clamped from 0.05 to 8 scene units.",
             {"center": _p("vector", [0, 0], min_value=-7, max_value=7), "color": _COLOR}, [_tracker()],
             ["growing circle", "changing radius", "circle radius"]),
    _binding("slider_dot", "Number Line Slider Dot", "Show a scalar's current location on a connected number line.",
             {"radius": _POINT_RADIUS, "color": _WARM},
             [_port("line", "Number Line", "mobject", required=True, requires_capabilities=["number_line"]), _tracker()],
             ["number line tracker", "moving number line point", "slider"], "Live Readouts"),
    _binding("trace_path", "Trace Moving Object", "Leave a trail behind a moving object. Set trail seconds to zero to keep its entire path.",
             {"color": _COLOR, "width": _p("number", 4, min=1, max=12), "trail_seconds": _p("number", 0, min=0, max=8)},
             [_point("object", "Moving Object")], ["motion trail", "trace path", "draw traveled route"], "Motion Paths"),
    _node("reactive.tracker_expression", "Calculated Tracker", "Trackers", "Read a bounded expression in a and b. Animate the input trackers; the result updates automatically.",
          "binding_tracker_expression", {"expression": _p("expression_ab", "a**2 + b")},
          inputs=[_tracker("left", "Tracker a"), _tracker("right", "Tracker b (defaults to 0)", required=False)],
          outputs=[_port("tracker", "Calculated Tracker", "tracker")], tags=["computed tracker", "combine scalars", "expression"], subcategory="Tracker Values"),
    _binding("vector_from_trackers", "Vector From Trackers", "Build a vector with independently tracked x and y components, optionally scaled by connected axes.",
             {"color": _COLOR}, [_tracker("x", "Horizontal Component"), _tracker("y", "Vertical Component"), _OPTIONAL_AXES],
             ["vector components", "two trackers", "moving vector"]),
    _binding("tangent_line", "Reactive Tangent", "Show the local slope at the tracked x value with a centered derivative estimate.",
             {"expression": _p("expression", "0.35*x**2"), "half_span": _p("number", 0.65, min=0.1, max=2.5), "color": _WARM},
             [_AXES, _tracker()], ["derivative", "instantaneous slope", "moving tangent"], "Reactive Calculus"),
    _binding("riemann_rectangles", "Reactive Riemann Rectangles", "Use the tracker as a rounded count of equal rectangles, from one to forty.",
             _CURVE_AREA, [_AXES, _tracker()], ["increase partitions", "integral approximation", "changing rectangle count"], "Reactive Calculus"),
    _binding("follow_object", "Follow Moving Object", "Keep a copy of an annotation at a fixed offset from a moving reference.",
             {"direction": _p("enum", "up", options=["up", "down", "left", "right"]), "gap": _p("number", 0.25, min=0, max=2)},
             [_point("object", "Annotation to Copy"), _point("reference", "Moving Reference")], ["attach label", "anchor callout", "follow object"]),
    _binding("interpolate_point", "Interpolate Moving Points", "Use a tracker from 0 to 1 to locate a point between two live endpoints.",
             {"radius": _POINT_RADIUS, "color": _WARM}, [*_TWO_POINTS, _tracker()],
             ["lerp", "interpolation", "between moving points"], "Motion Paths"),
]

REACTIVE_MANIM_SYMBOLS = {
    f"reactive.{key}": ("always_redraw", *symbols) for key, symbols in {
        "angle_marker": ("Arc",), "area_under_curve": ("Axes.get_area",),
        "coordinate_label": ("Axes.point_to_coords", "DecimalNumber"),
        "decimal_readout": ("DecimalNumber",), "distance_segment": ("Line", "DecimalNumber"),
        "function_curve": ("Axes.plot",), "orbit_path": ("Arc",), "parametric_point": ("Dot", "Axes.c2p"),
        "redraw_arrow": ("Arrow",), "redraw_circle": ("Circle",), "slider_dot": ("NumberLine.number_to_point", "Dot"),
        "vector_from_trackers": ("Arrow", "Axes.c2p"), "tangent_line": ("Line", "Axes.c2p"),
        "riemann_rectangles": ("Axes.get_riemann_rectangles",), "interpolate_point": ("Dot",),
    }.items()
}
REACTIVE_MANIM_SYMBOLS.update({
    "reactive.follow_object": ("Mobject.add_updater", "Mobject.next_to"),
    "reactive.trace_path": ("TracedPath",),
    "reactive.tracker_expression": ("ValueTracker.get_value",),
})

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
REACTIVE_PRESENTATION: dict[str, dict] = {
    "reactive.angle_marker": {"parameters": {"radius": {"help": "Radius of the arc that marks the angle."}}},
    "reactive.area_under_curve": {"parameters": {
        "x_min": {"label": "Left bound", "help": "Fixed left end of the shaded area.", "unit": "axis units"},
        "x_max": {"label": "Right limit", "help": "Largest x the tracked right end can reach.", "unit": "axis units"}}},
    "reactive.orbit_path": {"parameters": {"center": {"help": "Center of the arc, in scene coordinates."}}},
    "reactive.redraw_circle": {"parameters": {"center": {"help": "Center of the circle, in scene coordinates."}}},
    "reactive.parametric_point": {"parameters": {"radius": {"label": "Dot size", "help": "Radius of the dot."}}},
    "reactive.slider_dot": {"parameters": {"radius": {"label": "Dot size", "help": "Radius of the dot."}}},
    "reactive.interpolate_point": {"parameters": {"radius": {"label": "Dot size", "help": "Radius of the dot."}}},
    "reactive.trace_path": {"parameters": {"width": {"label": "Line width", "help": "Thickness of the trail.", "unit": None, "group": "Style"}}},
    "reactive.follow_object": {"parameters": {"direction": {"help": "Side of the reference where the copy is kept."}}},
}
