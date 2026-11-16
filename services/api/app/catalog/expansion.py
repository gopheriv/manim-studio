from __future__ import annotations

"""Typed definitions for the geometry and layout catalog families."""

from typing import Any

from .builders import COLOR, _node, _p, _port


def _object_input(port_id: str = "object", label: str = "Object") -> list[dict[str, Any]]:
    return [_port(port_id, label, "mobject", required=True)]


def _two_object_inputs(first: str = "object", second: str = "target") -> list[dict[str, Any]]:
    return [
        _port(first, "Object", "mobject", required=True),
        _port(second, "Reference", "mobject", required=True),
    ]


def _geometry(component_id: str, name: str, description: str, kind: str,
              parameters: dict[str, Any], inputs: list[dict[str, Any]] | None = None,
              tags: list[str] | None = None) -> dict[str, Any]:
    return _node(component_id, name, "Geometry", description, kind, parameters,
                 inputs=inputs, tags=tags, subcategory="Paths & Constructions")


_DIRECTION = _p("enum", "right", options=["right", "left", "up", "down", "upper_right", "upper_left", "lower_right", "lower_left"])
_AXIS = _p("enum", "vertical", options=["vertical", "horizontal", "depth"])
_TWO_POINTS = {
    "start": _p("vector", [-2, 0]),
    "end": _p("vector", [2, 0]),
}


GEOMETRY_COMPONENTS = [
    _geometry("geometry.angle_marker", "Angle Marker", "Mark the angle between two connected line objects.", "angle_marker",
              {"radius": _p("number", 0.45, min=0.05, max=2), "color": COLOR},
              [_port("line1", "First Line", "mobject", required=True), _port("line2", "Second Line", "mobject", required=True)], ["angle", "radians", "geometry"]),
    _geometry("geometry.dashed_line", "Dashed Line", "Draw a line segment with a configurable dash length.", "dashed_line",
              {**_TWO_POINTS, "dash_length": _p("number", 0.12, min=0.02, max=1), "color": COLOR}, tags=["dashed", "line", "path"]),
    _geometry("geometry.dashed_arrow", "Dashed Arrow", "Draw an arrow with a bounded number of visible dashes.", "dashed_arrow",
              {**_TWO_POINTS, "dash_count": _p("integer", 18, min=3, max=80), "dashed_ratio": _p("number", 0.55, min=0.1, max=0.9), "color": COLOR}, tags=["dashed", "arrow", "path"]),
    _geometry("geometry.curved_arrow", "Curved Arrow", "Draw a curved arrow between two points.", "curved_arrow",
              {**_TWO_POINTS, "angle": _p("number", 1.57, min=-6.28, max=6.28), "color": COLOR}, tags=["curved", "arrow", "direction"]),
    _geometry("geometry.curved_double_arrow", "Curved Double Arrow", "Draw a curved arrow with a tip at each endpoint.", "curved_double_arrow",
              {**_TWO_POINTS, "angle": _p("number", 1.57, min=-6.28, max=6.28), "color": COLOR}, tags=["curved", "double arrow", "direction"]),
    _geometry("geometry.tangent_line", "Tangent Line", "Draw the tangent to a connected graph at a normalized position along its path.", "tangent_line",
              {"alpha": _p("number", 0.5, min=0, max=1), "length": _p("number", 2, min=0.1, max=8), "color": COLOR}, _object_input("graph", "Graph"), ["tangent", "slope", "calculus"]),
    _geometry("geometry.secant_line", "Secant Line", "Draw a chord between two positions on a connected graph.", "secant_line",
              {"alpha_start": _p("number", 0.3, min=0, max=1), "alpha_end": _p("number", 0.7, min=0, max=1), "color": COLOR}, _object_input("graph", "Graph"), ["secant", "chord", "calculus"]),
    _geometry("geometry.cubic_bezier", "Cubic Bézier Curve", "Draw a cubic Bézier curve from two anchors and two control handles.", "cubic_bezier",
              {"points": _p("vector_list", [[-2, 0], [-1, 2], [1, -2], [2, 0]], min_items=4, max_items=4), "color": COLOR}, tags=["bezier", "control points", "curve"]),
    _geometry("geometry.quadratic_bezier", "Quadratic Bézier Curve", "Draw a quadratic Bézier curve from two anchors and one control point.", "quadratic_bezier",
              {"points": _p("vector_list", [[-2, 0], [0, 2], [2, 0]], min_items=3, max_items=3), "color": COLOR}, tags=["bezier", "control point", "curve"]),
    _geometry("geometry.arc_between_points", "Arc Between Points", "Draw the shorter or longer circular arc between two endpoints.", "arc_between_points",
              {**_TWO_POINTS, "angle": _p("number", 1.57, min=-6.28, max=6.28), "color": COLOR}, tags=["arc", "endpoints", "circle"]),
    _geometry("geometry.annulus", "Annulus", "Draw the ring-shaped region between two concentric circles.", "annulus",
              {"inner_radius": _p("number", 0.6, min=0.05, max=8), "outer_radius": _p("number", 1.5, min=0.1, max=10), "fill_opacity": _p("number", 0.65, min=0, max=1), "color": COLOR}, tags=["ring", "area", "circles"]),
    _geometry("geometry.sector", "Circular Sector", "Draw a filled circular sector from a radius and angle interval.", "sector",
              {"radius": _p("number", 1.5, min=0.05, max=8), "start_angle": _p("number", 0, min=-6.28, max=6.28), "angle": _p("number", 1.57, min=0.01, max=6.28), "fill_opacity": _p("number", 0.65, min=0, max=1), "color": COLOR}, tags=["sector", "area", "circle"]),
    _geometry("geometry.annular_sector", "Annular Sector", "Draw a ring segment between inner and outer radii.", "annular_sector",
              {"inner_radius": _p("number", 0.6, min=0.05, max=8), "outer_radius": _p("number", 1.5, min=0.1, max=10), "start_angle": _p("number", 0, min=-6.28, max=6.28), "angle": _p("number", 1.57, min=0.01, max=6.28), "fill_opacity": _p("number", 0.65, min=0, max=1), "color": COLOR}, tags=["sector", "annulus", "area"]),
    _geometry("geometry.right_angle_marker", "Right Angle Marker", "Mark the right angle formed by two connected line objects.", "right_angle_marker",
              {"length": _p("number", 0.35, min=0.05, max=1), "color": COLOR},
              [_port("line1", "First Line", "mobject", required=True), _port("line2", "Second Line", "mobject", required=True)], ["right angle", "perpendicular"]),
    _geometry("geometry.smooth_path", "Smooth Path", "Draw a smooth path through a bounded list of control points.", "smooth_path",
              {"points": _p("vector_list", [[-2, -1], [-1, 1], [1, -1], [2, 1]], min_items=2, max_items=20), "color": COLOR}, tags=["smooth", "curve", "path"]),
    _geometry("geometry.boolean_union", "Boolean Union", "Combine two connected filled shapes into their geometric union.", "boolean_union", {"color": COLOR}, _two_object_inputs("subject", "clip"), ["union", "set operation", "shape"]),
    _geometry("geometry.boolean_intersection", "Boolean Intersection", "Show only the overlapping area of two connected filled shapes.", "boolean_intersection", {"color": COLOR}, _two_object_inputs("subject", "clip"), ["intersection", "overlap", "set operation"]),
    _geometry("geometry.boolean_difference", "Boolean Difference", "Subtract the second connected filled shape from the first.", "boolean_difference", {"color": COLOR}, _two_object_inputs("subject", "clip"), ["difference", "subtract", "set operation"]),
    _geometry("geometry.boolean_exclusion", "Boolean Exclusion", "Show the parts of two filled shapes that are not shared.", "boolean_exclusion", {"color": COLOR}, _two_object_inputs("subject", "clip"), ["symmetric difference", "exclusive or", "set operation"]),
    _geometry("geometry.double_arrow", "Double Arrow", "Draw a straight arrow with a tip at both ends.", "double_arrow",
              {**_TWO_POINTS, "color": COLOR}, tags=["two directions", "arrow", "vector"]),
    _geometry("geometry.tangent_marker", "Tangent Direction Marker", "Show a short arrow in the tangent direction of a connected curve.", "tangent_marker",
              {"alpha": _p("number", 0.5, min=0, max=1), "length": _p("number", 0.8, min=0.1, max=3), "color": COLOR}, _object_input("graph", "Graph"), ["tangent direction", "derivative", "calculus"]),
    _geometry("geometry.endpoint_brace", "Endpoint Brace", "Place a brace between two coordinate endpoints.", "endpoint_brace",
              {"start": _p("vector", [-1, 0]), "end": _p("vector", [1, 0]), "direction": _p("enum", "down", options=["up", "down", "left", "right"]), "color": COLOR}, tags=["brace", "distance", "annotation"]),
]


def _layout(component_id: str, name: str, description: str, kind: str,
            parameters: dict[str, Any], inputs: list[dict[str, Any]] | None = None,
            tags: list[str] | None = None) -> dict[str, Any]:
    return _node(component_id, name, "Layout & Styling", description, kind, parameters,
                 inputs=inputs or _object_input(), tags=tags, subcategory="Arrange and Style")


LAYOUT_COMPONENTS = [
    _layout("layout.arrange", "Arrange Objects", "Place connected objects in a row or column with consistent spacing.", "layout_arrange",
            {"direction": _DIRECTION, "buff": _p("number", 0.25, min=0, max=2)},
            [_port("objects", "Objects", "mobject", required=True, multiple=True)], ["arrange", "layout", "spacing"]),
    _layout("layout.arrange_grid", "Arrange in Grid", "Arrange multiple connected objects into a regular row-and-column grid.", "layout_arrange_grid",
            {"rows": _p("integer", 2, min=1, max=8), "cols": _p("integer", 2, min=1, max=8), "buff_x": _p("number", 0.3, min=0, max=2), "buff_y": _p("number", 0.3, min=0, max=2)},
            [_port("objects", "Objects", "mobject", required=True, multiple=True)], ["grid", "arrange", "layout"]),
    _layout("layout.next_to", "Place Next To", "Position one object beside a reference object in a chosen direction.", "layout_next_to",
            {"direction": _DIRECTION, "buff": _p("number", 0.25, min=0, max=3)}, _two_object_inputs(), ["position", "layout", "relative"]),
    _layout("layout.align_to", "Align Objects", "Align one object to a reference edge or axis.", "layout_align_to",
            {"direction": _p("enum", "left", options=["left", "right", "up", "down"] )}, _two_object_inputs(), ["align", "layout"]),
    _layout("layout.to_edge", "Place at Edge", "Move an object to a selected edge of the scene frame.", "layout_to_edge",
            {"direction": _DIRECTION, "buff": _p("number", 0.3, min=0, max=2)}, tags=["edge", "frame", "layout"]),
    _layout("layout.to_corner", "Place at Corner", "Move an object to a selected corner of the scene frame.", "layout_to_corner",
            {"direction": _p("enum", "upper_right", options=["upper_right", "upper_left", "lower_right", "lower_left"]), "buff": _p("number", 0.3, min=0, max=2)}, tags=["corner", "frame", "layout"]),
    _layout("layout.center", "Center Object", "Center an object at the origin of the scene.", "layout_center", {}, tags=["center", "origin", "layout"]),
    _layout("layout.match_width", "Match Width", "Resize an object to the width of a connected reference object.", "layout_match_width", {}, _two_object_inputs(), ["match width", "layout"]),
    _layout("layout.match_height", "Match Height", "Resize an object to the height of a connected reference object.", "layout_match_height", {}, _two_object_inputs(), ["match height", "layout"]),
    _layout("layout.match_x", "Match Horizontal Position", "Align an object with a reference object's horizontal center.", "layout_match_x", {}, _two_object_inputs(), ["horizontal", "align", "layout"]),
    _layout("layout.match_y", "Match Vertical Position", "Align an object with a reference object's vertical center.", "layout_match_y", {}, _two_object_inputs(), ["vertical", "align", "layout"]),
    _layout("layout.fit_frame", "Fit Object to Frame", "Scale an object down, when needed, so it fits within the selected frame bounds.", "layout_fit_frame",
            {"max_width": _p("number", 10, min=0.5, max=20), "max_height": _p("number", 5.5, min=0.5, max=12)}, tags=["fit", "frame", "layout"]),
    _layout("layout.set_fill", "Set Fill", "Set a vector object's fill color and opacity.", "layout_set_fill",
            {"color": COLOR, "opacity": _p("number", 0.35, min=0, max=1)}, tags=["fill", "color", "style"]),
    _layout("layout.set_stroke", "Set Stroke", "Set a vector object's stroke color, width, and opacity.", "layout_set_stroke",
            {"color": COLOR, "width": _p("number", 3, min=0, max=20), "opacity": _p("number", 1, min=0, max=1)}, tags=["stroke", "outline", "style"]),
    _layout("layout.set_color", "Set Color", "Set the color of a connected object and its subobjects.", "layout_set_color", {"color": COLOR}, tags=["color", "style"]),
    _layout("layout.set_opacity", "Set Opacity", "Set the overall opacity of an object between transparent and fully visible.", "layout_set_opacity",
            {"opacity": _p("number", 0.6, min=0, max=1)}, tags=["opacity", "transparency", "style"]),
    _layout("layout.set_z_index", "Set Layer Order", "Set the object's draw order so foreground objects appear above background objects.", "layout_set_z_index",
            {"z_index": _p("integer", 2, min=-20, max=20)}, tags=["layer", "z index", "depth"]),
    _layout("layout.set_depth", "Set Depth", "Move an object along the scene's depth axis.", "layout_set_depth",
            {"z": _p("number", -1, min=-8, max=8)}, tags=["depth", "z position", "3d"]),
    _layout("layout.set_shade_in_3d", "Set 3D Shading", "Enable or disable vector-object shading for 3D scenes.", "layout_set_shade_in_3d",
            {"enabled": _p("boolean", True)}, tags=["shade", "3d", "style"]),
    _layout("layout.set_sheen", "Set Sheen", "Set the bounded sheen highlight on a vector object.", "layout_set_sheen",
            {"factor": _p("number", 0.35, min=-1, max=1), "direction": _p("vector", [-1, 1])}, tags=["sheen", "highlight", "3d"]),
    _layout("layout.copy_object", "Copy Object", "Create an independent copy that can be positioned or styled separately.", "layout_copy", {}, tags=["copy", "duplicate", "object"]),
    _layout("layout.reverse_points", "Reverse Path Direction", "Reverse a vector path's point order for path-following animations.", "layout_reverse_points", {}, tags=["reverse", "path", "direction"]),
    _layout("layout.flip", "Flip Object", "Reflect an object across a selected scene axis.", "layout_flip",
            {"axis": _p("enum", "vertical", options=["vertical", "horizontal"])}, tags=["reflect", "flip", "mirror"]),
    _layout("layout.stretch", "Stretch Object", "Stretch an object along one axis by a positive factor.", "layout_stretch",
            {"factor": _p("number", 1.5, min=0.1, max=4), "axis": _AXIS}, tags=["stretch", "scale", "geometry"]),
    _layout("layout.stretch_to_width", "Stretch to Width", "Change an object's width while keeping its height fixed.", "layout_stretch_width",
            {"width": _p("number", 3, min=0.1, max=20)}, tags=["width", "resize", "layout"]),
    _layout("layout.stretch_to_height", "Stretch to Height", "Change an object's height while keeping its width fixed.", "layout_stretch_height",
            {"height": _p("number", 2, min=0.1, max=12)}, tags=["height", "resize", "layout"]),
    _layout("layout.rotate_about_point", "Rotate About Point", "Rotate an object around a chosen coordinate instead of its center.", "layout_rotate_about_point",
            {"angle": _p("number", 1.57, min=-6.28, max=6.28), "point": _p("vector", [0, 0])}, tags=["rotate", "pivot", "geometry"]),
    _layout("layout.scale_about_point", "Scale About Point", "Scale an object around a chosen coordinate instead of its center.", "layout_scale_about_point",
            {"factor": _p("number", 1.5, min=0.1, max=5), "point": _p("vector", [0, 0])}, tags=["scale", "pivot", "geometry"]),
    _layout("layout.set_color_gradient", "Set Color Gradient", "Apply a two-color gradient across an object's subobjects.", "layout_set_color_gradient",
            {"start_color": _p("color", "#58a6ff"), "end_color": _p("color", "#f1c27d")}, tags=["gradient", "color", "style"]),
]


EXPANSION_COMPONENTS = [*GEOMETRY_COMPONENTS, *LAYOUT_COMPONENTS]

EXPANDED_MANIM_SYMBOLS = {
    "geometry.angle_marker": ("Angle",), "geometry.dashed_line": ("DashedLine",),
    "geometry.dashed_arrow": ("DashedVMobject", "Arrow"), "geometry.curved_arrow": ("CurvedArrow",),
    "geometry.curved_double_arrow": ("CurvedDoubleArrow",), "geometry.tangent_line": ("TangentLine",),
    "geometry.secant_line": ("Line", "VMobject.point_from_proportion"), "geometry.cubic_bezier": ("CubicBezier",),
    "geometry.quadratic_bezier": ("CubicBezier",), "geometry.arc_between_points": ("ArcBetweenPoints",),
    "geometry.annulus": ("Annulus",), "geometry.sector": ("Sector",),
    "geometry.annular_sector": ("AnnularSector",), "geometry.right_angle_marker": ("RightAngle",),
    "geometry.smooth_path": ("VMobject.set_points_smoothly",), "geometry.boolean_union": ("Union",),
    "geometry.boolean_intersection": ("Intersection",), "geometry.boolean_difference": ("Difference",),
    "geometry.boolean_exclusion": ("Exclusion",), "geometry.double_arrow": ("DoubleArrow",),
    "geometry.tangent_marker": ("TangentLine", "Arrow"), "geometry.endpoint_brace": ("BraceBetweenPoints",),
    "layout.arrange": ("Mobject.arrange",), "layout.arrange_grid": ("Mobject.arrange_in_grid",),
    "layout.next_to": ("Mobject.next_to",), "layout.align_to": ("Mobject.align_to",),
    "layout.to_edge": ("Mobject.to_edge",), "layout.to_corner": ("Mobject.to_corner",),
    "layout.center": ("Mobject.move_to",), "layout.match_width": ("Mobject.match_width",),
    "layout.match_height": ("Mobject.match_height",), "layout.match_x": ("Mobject.match_x",),
    "layout.match_y": ("Mobject.match_y",), "layout.fit_frame": ("Mobject.scale_to_fit_width", "Mobject.scale_to_fit_height"),
    "layout.set_fill": ("VMobject.set_fill",), "layout.set_stroke": ("VMobject.set_stroke",),
    "layout.set_color": ("Mobject.set_color",), "layout.set_opacity": ("VMobject.set_opacity",),
    "layout.set_z_index": ("Mobject.set_z_index",), "layout.set_depth": ("Mobject.set_z",),
    "layout.set_shade_in_3d": ("VMobject.set_shade_in_3d",), "layout.set_sheen": ("VMobject.set_sheen",),
    "layout.copy_object": ("Mobject.copy",), "layout.reverse_points": ("VMobject.reverse_points",),
    "layout.flip": ("Mobject.flip",), "layout.stretch": ("Mobject.stretch",),
    "layout.stretch_to_width": ("Mobject.stretch_to_fit_width",),
    "layout.stretch_to_height": ("Mobject.stretch_to_fit_height",),
    "layout.rotate_about_point": ("Mobject.rotate",), "layout.scale_about_point": ("Mobject.scale",),
    "layout.set_color_gradient": ("Mobject.set_color_by_gradient",),
}

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
EXPANSION_PRESENTATION: dict[str, dict] = {
    "geometry.angle_marker": {"parameters": {"radius": {"help": "Radius of the arc that marks the angle."}}},
    "geometry.curved_arrow": {"parameters": {"angle": {"label": "Bend", "help": "How strongly the arrow curves; 0 is straight and the sign picks the side."}}},
    "geometry.curved_double_arrow": {"parameters": {"angle": {"label": "Bend", "help": "How strongly the arrow curves; 0 is straight and the sign picks the side."}}},
    "geometry.tangent_line": {"parameters": {"length": {"help": "Length of the tangent segment."}}},
    "geometry.cubic_bezier": {"parameters": {"points": {"help": "Start, first handle, second handle and end, in scene coordinates."}}},
    "geometry.quadratic_bezier": {"parameters": {"points": {"help": "Start, control point and end, in scene coordinates."}}},
    "geometry.smooth_path": {"parameters": {"points": {"label": "Points", "help": "Points the curve passes through, in order, in scene coordinates."}}},
    "geometry.arc_between_points": {"parameters": {"angle": {"label": "Sweep", "help": "Angle the arc covers between the two points; larger values bulge more."}}},
    "geometry.sector": {"parameters": {"angle": {"label": "Sweep", "help": "Angle the sector covers, anticlockwise from its start angle."}}},
    "geometry.annular_sector": {"parameters": {"angle": {"label": "Sweep", "help": "Angle the segment covers, anticlockwise from its start angle."}}},
    "geometry.right_angle_marker": {"parameters": {"length": {"label": "Size", "help": "Side length of the square corner mark."}}},
    "geometry.tangent_marker": {"parameters": {"length": {"label": "Arrow length", "help": "Length of the direction arrow."}}},
    "geometry.endpoint_brace": {"parameters": {"direction": {"help": "Side of the segment the brace bulges towards."}}},
    "layout.arrange": {"parameters": {
        "direction": {"label": "Direction", "help": "Direction in which each object is placed after the previous one."},
        "buff": {"label": "Spacing", "help": "Space between neighbouring objects."}}},
    "layout.arrange_grid": {"summary": ["rows", "cols"], "parameters": {"rows": {"help": "Number of rows in the grid.", "group": "Shape"}}},
    "layout.align_to": {"parameters": {"direction": {"label": "Edge", "help": "Edge of the object that is lined up with the same edge of the reference."}}},
    "layout.to_edge": {"parameters": {
        "direction": {"label": "Edge", "help": "Frame edge the object moves to."},
        "buff": {"label": "Margin", "help": "Distance kept from the frame edge."}}},
    "layout.to_corner": {"parameters": {
        "direction": {"label": "Corner", "help": "Frame corner the object moves to."},
        "buff": {"label": "Margin", "help": "Distance kept from the frame edges."}}},
    "layout.set_fill": {"summary": ["opacity"]},
    "layout.set_stroke": {"summary": ["width"], "parameters": {
        "width": {"label": "Stroke width", "help": "Thickness of the outline.", "unit": None, "group": "Style"}}},
    "layout.set_opacity": {"summary": ["opacity"]},
    "layout.set_z_index": {"summary": ["z_index"]},
    "layout.set_sheen": {"parameters": {"factor": {"label": "Strength", "help": "Strength of the highlight; negative values darken instead.", "group": "Style"}}},
    "layout.flip": {"parameters": {"axis": {"label": "Flip", "help": "Which way the object is mirrored.",
                                           "optionLabels": {"vertical": "Top to bottom", "horizontal": "Left to right"}}}},
    "layout.stretch": {"parameters": {
        "factor": {"label": "Stretch factor", "help": "How much longer the object becomes along the chosen axis; 1 leaves it unchanged."},
        "axis": {"help": "Axis the object is stretched along."}}},
    "layout.stretch_to_width": {"parameters": {"width": {"label": "New width", "help": "Width the object is stretched to; its height stays the same."}}},
    "layout.stretch_to_height": {"parameters": {"height": {"label": "New height", "help": "Height the object is stretched to; its width stays the same."}}},
    "layout.rotate_about_point": {"parameters": {"angle": {"help": "How far the object turns about the pivot; positive is anticlockwise."}}},
}
