"""Editor presentation for every block: labels, help, units, grouping, widgets, icons and node-card summaries.

Presentation is kept apart from the parameter schema. Validation, the IR, generated code and the catalog sent to
the model read `parameters`; the editor reads `presentation`. Wording can change without touching either.

Resolution order for one parameter: the block's own override, then the glossary entry for "name:type", then the
glossary entry for "name". Anything still missing is reported by `presentation_issues` and fails the release gate.
"""
from __future__ import annotations

from typing import Any

# Ordered: the inspector shows groups in this order.
GROUPS = ("Content", "Math", "Data", "Shape", "Physics", "Position", "Range", "Camera", "Output", "Check", "Options", "Style")

WIDGETS_BY_TYPE: dict[str, tuple[str, ...]] = {
    "number": ("number", "slider", "angle"),
    "integer": ("integer",),
    "boolean": ("toggle",),
    "enum": ("select",),
    "color": ("color",),
    "text": ("text", "multiline"),
    "formula": ("formula",),
    "expression": ("expression",),
    "vector": ("point",),
    "vector3": ("point3",),
    "vector_list": ("point_list",),
    "number_list": ("number_list",),
    "text_list": ("text_list",),
    "color_list": ("color_list",),
    "matrix": ("matrix",),
    "text_matrix": ("text_matrix",),
}

EXPRESSION_VARIABLES = {
    "expression": ("x",), "expression2d": ("x", "y"), "expression_theta": ("theta",), "expression_t": ("t",),
    "expression_uv": ("u", "v"), "expression_z": ("z",), "expression_xt": ("x", "t"), "expression_ab": ("a", "b"),
}

PORT_TYPE_LABELS = {
    "mobject": "Object", "animation": "Animation", "tracker": "Tracker", "scene": "Scene settings",
    "algebra_vector": "Vector value", "algebra_matrix": "Matrix value", "matrix_calculation": "Matrix result",
    "mass": "Mass", "velocity": "Velocity", "force": "Force", "acceleration": "Acceleration", "position": "Position",
    "momentum": "Momentum", "impulse": "Impulse", "energy": "Energy", "analytic_trajectory": "Trajectory",
    "geometry_reference": "Shape reference", "geometry_point": "Point reference", "tangent_segment": "Tangent segment",
    "symbolic_expression": "Expression",
}

CAPABILITY_LABELS = {
    "coordinate_system": "a coordinate system", "two_dimensional_axes": "2D axes", "three_dimensional_axes": "3D Axes",
    "polar_coordinate_system": "a Polar Plane", "complex_coordinate_system": "a Complex Plane", "number_line": "a Number Line",
    "network_graph": "a network", "undirected_network": "an undirected network", "matchable_equation": "Matchable Math Terms",
    "function_graph": "a Function Graph", "mutable_tracker": "a Number Tracker", "groupable_animation": "an animation",
    "straight_arrow": "a straight arrow", "three_dimensional_point": "a 3D Point", "three_dimensional_vector": "a 3D Vector",
    "three_dimensional_curve": "a 3D curve", "height_surface": "a Height Surface",
}

ICONS = frozenset({
    "scene", "camera", "background", "resolution", "frame-rate",
    "circle", "square", "rectangle", "triangle", "polygon", "line", "arrow", "vector", "dot", "axes", "grid", "function",
    "ellipse", "arc", "star", "brace", "frame", "group", "dashed", "curve", "angle", "combine", "sector", "ring", "path", "tangent",
    "arrange", "align", "edge", "resize", "style", "layer", "copy", "flip", "rotate", "scale", "move",
    "text", "formula", "terms", "annotation", "list", "code", "number", "table", "legend", "label",
    "area", "bars", "marker", "plane", "number-line", "polar", "field", "contour", "series",
    "histogram", "scatter", "trend", "pie", "box-plot",
    "network", "tree", "route", "highlight",
    "cube", "sphere", "cone", "cylinder", "torus", "surface",
    "matrix", "value", "tracker", "readout",
    "reveal", "hide", "emphasis", "transform", "sequence", "wait", "repeat", "verify",
    "force", "mass", "energy", "pendulum", "spring", "projectile", "collision", "motion",
})

U = "units"          # Manim scene units
AX = "axis units"    # data units of the connected axes
_FUNCTIONS = "You can use + - * / ^, pi, e, sin, cos, tan, exp, ln, sqrt and abs."


def _g(label: str, help: str, group: str, **meta: Any) -> dict[str, Any]:
    return {"label": label, "help": help, "group": group, **meta}


# One entry per parameter name, or "name:type" where one name has several types.
GLOSSARY: dict[str, dict[str, Any]] = {
    "after": _g("After", "Formula shown to the right of the arrow.", "Content"),
    "alignment": _g("Alignment", "How the lines are aligned with each other.", "Options"),
    "allow_inconclusive": _g("Allow inconclusive", "Let the scene compile when the check can neither prove nor disprove the claim.", "Check"),
    "alpha": _g("Position along path", "Where along the connected path, from 0 (start) to 1 (end), measured by path length.", "Position", widget="slider"),
    "alpha_end": _g("End position", "Where the chord ends along the graph, from 0 (start) to 1 (end), measured by path length.", "Position", widget="slider"),
    "alpha_start": _g("Start position", "Where the chord starts along the graph, from 0 (start) to 1 (end), measured by path length.", "Position", widget="slider"),
    "amplitude": _g("Amplitude", "Largest displacement from the rest position.", "Physics", unit="m"),
    "amplitude_degrees": _g("Swing amplitude", "Largest angle of the swing from vertical.", "Physics", unit="°"),
    "angle": _g("Angle", "Angle in radians; π ≈ 3.14 is a half turn. Positive is anticlockwise.", "Shape", unit="rad", widget="angle"),
    "angle_degrees": _g("Angle", "Angle in degrees.", "Physics", unit="°"),
    "arc_angle": _g("Arc angle", "How far each path bows out while the objects swap; 0 moves them in straight lines.", "Options", unit="°"),
    "assumption": _g("Assumption", "Extra assumption about the variable that the proof may use.", "Check",
                     optionLabels={"none": "None", "positive": "x > 0", "nonnegative": "x ≥ 0", "nonzero": "x ≠ 0"}),
    "at_x": _g("At x", "x-value where it is drawn, in the axes' units.", "Math", unit=AX),
    "ax": _g("Acceleration x", "Horizontal acceleration. Used when no Acceleration block is connected.", "Physics", unit="m/s²"),
    "ay": _g("Acceleration y", "Vertical acceleration; negative is downward. Used when no Acceleration block is connected.", "Physics", unit="m/s²"),
    "axis": _g("Axis", "Axis the change applies to.", "Options"),
    "background": _g("Background", "Background color of the whole scene.", "Output"),
    "base_radius": _g("Base radius", "Radius of the cone's circular base.", "Shape", unit=U),
    "before": _g("Before", "Formula shown to the left of the arrow.", "Content"),
    "bins": _g("Bins", "Number of equal-width intervals between Minimum and Maximum.", "Data"),
    "bottom": _g("Bottom", "y-value of the lower edge.", "Range", unit=AX),
    "buff": _g("Gap", "Space left between this and the object it is placed against.", "Position", unit=U),
    "buff_x": _g("Column gap", "Horizontal space between neighbouring columns.", "Position", unit=U),
    "buff_y": _g("Row gap", "Vertical space between neighbouring rows.", "Position", unit=U),
    "cap": _g("Closed ends", "Close the open ends with flat discs.", "Options"),
    "cap_width": _g("Cap width", "Width of the short line at each end of an error bar, along x.", "Shape", unit=AX),
    "center": _g("Center", "Center point in scene coordinates.", "Position", unit=U),
    "center:vector3": _g("Center", "Center of the solid in scene coordinates (x, y, z).", "Position", unit=U),
    "center_x": _g("Center x", "Horizontal position of the equilibrium point.", "Position", unit="m"),
    "center_y": _g("Center y", "Vertical position of the equilibrium point.", "Position", unit="m"),
    "code": _g("Code", "Source code to display. It is shown, never run.", "Content", widget="multiline"),
    "coils": _g("Coils", "Number of zigzag turns drawn in the spring.", "Shape"),
    "color": _g("Color", "Main color of what this block draws.", "Style"),
    "colors": _g("Colors", "One color per item, in order. Extra colors are ignored.", "Style"),
    "cols": _g("Columns", "Number of columns in the grid.", "Shape"),
    "column": _g("Column", "Column of the entry to frame; 0 is the first column.", "Data"),
    "columns": _g("Columns", "Number of sample points across the x range.", "Data"),
    "component": _g("Component", "Which component of the motion is plotted.", "Physics",
                    optionLabels={"x": "x (horizontal)", "y": "y (vertical)"}),
    "coordinates": _g("Coordinates", "The vector's x and y components.", "Data"),
    "count": _g("Repeats", "How many times the animation plays within its timeline event.", "Options"),
    "dash_count": _g("Dashes", "Number of dashes along the arrow.", "Shape"),
    "dash_length": _g("Dash length", "Length of each dash.", "Shape", unit=U),
    "dashed_ratio": _g("Dash ratio", "Fraction of each dash-and-gap pair that is drawn; higher means longer dashes.", "Shape", widget="slider"),
    "decimal_places": _g("Decimal places", "Digits shown after the decimal point.", "Options"),
    "decimals": _g("Decimal places", "Digits shown after the decimal point.", "Options"),
    "degree": _g("Degree", "Highest power of x kept in the polynomial.", "Math"),
    "degrees_per_second": _g("Speed", "Rotation rate; negative values turn the other way.", "Camera", unit="°/s"),
    "delta": _g("Step", "Small change in x used for the estimate.", "Math", unit=AX),
    "deviations": _g("Standard deviations", "Half-width of the shaded band, in standard deviations from the mean.", "Data"),
    "dimensions": _g("Size", "Width, height and depth of the solid.", "Shape", unit=U, axisLabels=["Width", "Height", "Depth"]),
    "direction": _g("Side", "Side of the reference on which this is placed.", "Position"),
    "direction:vector": _g("Direction", "Direction the highlight runs across the object, as (x, y).", "Style"),
    "displacement": _g("Initial displacement", "Starting displacement from the equilibrium point.", "Physics", unit="m"),
    "displacement:vector": _g("Displacement", "How far the object moves, as (x, y).", "Physics", unit="m"),
    "domain": _g("Domain", "Number set the variable ranges over.", "Check",
                 optionLabels={"real": "Real numbers", "integer": "Integers", "complex": "Complex numbers"}),
    "dt": _g("Step size", "Simulation step for tracing each line; smaller is smoother and slower.", "Options"),
    "duration": _g("Duration", "Physical time covered by the path.", "Physics", unit="s"),
    "dx": _g("Rectangle width", "Width of each rectangle along x.", "Math", unit=AX),
    "edge_color": _g("Edge color", "Color of the edges.", "Style"),
    "edges": _g("Edges", "Pairs of vertex numbers to connect.", "Data", axisLabels=["From", "To"]),
    "enabled": _g("Shading", "Shade the object by its orientation to the light in 3D scenes.", "Options"),
    "end": _g("End", "End point in scene coordinates.", "Position", unit=U),
    "end:vector3": _g("End", "End point in the axes' coordinates (x, y, z).", "Position", unit=AX),
    "end_color": _g("End color", "Color at the end of the gradient.", "Style"),
    "end_vertex": _g("End vertex", "Number of the vertex where the path ends.", "Data"),
    "entries": _g("Entries", "Matrix entries, row by row.", "Data"),
    "entries:text_matrix": _g("Cells", "Table cells, row by row. Each cell is typeset as math.", "Content"),
    "errors": _g("Errors", "Half-height of each error bar, one per data point, in the y-axis units.", "Data", unit=AX),
    "expected": _g("Expected", "Expression the result is compared with.", "Check"),
    "expected:text_matrix": _g("Expected result", "Exact expected entries. Use integers, decimals or fractions such as 1/2.", "Check"),
    "expected:vector": _g("Expected position", "(x, y) position the path should reach at the given time.", "Check", unit="m"),
    "expression": _g("Expression", f"Function of x. {_FUNCTIONS}", "Math"),
    "expression:expression2d": _g("Expression", f"Function of x and y. {_FUNCTIONS}", "Math"),
    "expression:expression_ab": _g("Formula", f"Formula in a (first tracker) and b (second tracker). {_FUNCTIONS}", "Math"),
    "expression:expression_xt": _g("Expression", f"Function of x and the tracker value t. {_FUNCTIONS}", "Math"),
    "expression:expression_z": _g("Map", "Function of the complex number z, for example z^2.", "Math"),
    "extent": _g("Extent", "How far it reaches each side of the center.", "Shape"),
    "factor": _g("Scale factor", "Size multiplier; 1 keeps the current size.", "Shape"),
    "fill_opacity": _g("Fill opacity", "How solid the fill is, from 0 (clear) to 1 (opaque).", "Style", widget="slider"),
    "first_factor": _g("First coefficient", "Number the first vector is multiplied by.", "Math"),
    "font_size": _g("Font size", "Text size; 48 is Manim's default.", "Style"),
    "force_scale": _g("Force scale", "Scene units drawn per newton. Lower it for large forces.", "Shape", unit="units/N"),
    "fraction": _g("Position along curve", "Where along the curve, from 0 (start) to 1 (end), measured by path length.", "Position", widget="slider"),
    "frame_height": _g("Frame height", "Height of the visible area.", "Camera", unit=U),
    "frame_rate": _g("Frame rate", "Frames per second in the output video.", "Output", unit="fps"),
    "frame_width": _g("Frame width", "Width of the visible area.", "Camera", unit=U),
    "frequency": _g("Frequency", "Complete oscillations per second.", "Physics", unit="Hz"),
    "function": _g("Function", "Function approximated around x = 0.", "Math",
                   optionLabels={"exp": "eˣ", "sin": "sin x", "cos": "cos x", "geometric": "1 / (1 − x)"}),
    "g": _g("Gravity g", "Strength of gravity. The vector points straight down.", "Physics", unit="m/s²"),
    "gap": _g("Gap", "Space kept between the copy and the reference.", "Position", unit=U),
    "gravity": _g("Gravity", "Gravitational acceleration.", "Physics", unit="m/s²"),
    "half_span": _g("Half width", "How far the tangent extends each side of the point, along x.", "Shape", unit=AX),
    "half_width": _g("Half width", "How far the tangent extends each side of the point, along x.", "Shape", unit=AX),
    "height": _g("Height", "Vertical size.", "Shape", unit=U),
    "include_sign": _g("Show plus sign", "Show a + in front of positive values.", "Options"),
    "include_underline": _g("Underline", "Draw a line under the title.", "Options"),
    "initial_height": _g("Launch height", "Height the projectile starts from.", "Physics", unit="m"),
    "initial_value": _g("Initial value", "Value of y at the initial x.", "Math"),
    "initial_velocity": _g("Initial velocity", "Starting velocity along the spring; positive is to the right.", "Physics", unit="m/s"),
    "initial_x": _g("Initial x", "x-value where the initial value applies.", "Math"),
    "inner_radius": _g("Inner radius", "Radius of the inner edge. Must be smaller than the outer radius.", "Shape", unit=U),
    "interval": _g("Interval", "Lower and upper bound for x.", "Check", axisLabels=["From", "To"]),
    "items": _g("Items", "One bullet per entry.", "Content"),
    "label": _g("Label", "Text of the label.", "Content"),
    "labels": _g("Labels", "One label per item, in order.", "Content"),
    "lag_ratio": _g("Lag", "How far through one action the next one starts: near 0 they overlap almost fully, near 1 they play one after another.", "Options", widget="slider"),
    "language": _g("Language", "Language used for syntax highlighting.", "Options",
                   optionLabels={"python": "Python", "javascript": "JavaScript", "text": "Plain text"}),
    "layout": _g("Layout", "How the vertices are arranged.", "Shape"),
    "left": _g("Left bound", "x-value where the region starts.", "Range", unit=AX),
    "left_value": _g("Left value", "y-value approached from the left; drawn as a filled dot.", "Math", unit=AX),
    "length": _g("Length", "Length on screen.", "Shape", unit=U),
    "level": _g("Level", "Coordinate on the remaining axis where the grid sits.", "Position", unit=AX),
    "levels": _g("Levels", "Values of the function at which a contour is drawn.", "Math"),
    "lever_arm": _g("Lever arm", "Where the force acts, measured from the pivot, as (x, y).", "Physics", unit="m"),
    "lines": _g("Lines", "Number of curves drawn in each direction.", "Shape"),
    "lines:text_list": _g("Lines", "One line of text per entry.", "Content"),
    "lower": _g("Lower curve", f"Function of x that bounds the region from below. {_FUNCTIONS}", "Math"),
    "markup": _g("Markup", "Text with Pango markup such as <b>, <i> or <span foreground=\"#58a6ff\">.", "Content", widget="multiline"),
    "mass": _g("Mass", "Inertial mass.", "Physics", unit="kg"),
    "matrix": _g("Matrix", "2×2 matrix to apply. Its columns are where the basis vectors land.", "Math"),
    "max_height": _g("Maximum height", "The object is scaled down until it is no taller than this.", "Shape", unit=U),
    "max_width": _g("Maximum width", "The object is scaled down until it is no wider than this.", "Shape", unit=U),
    "maximum": _g("Maximum", "Largest value shown.", "Range"),
    "maximum_index": _g("Last index", "Largest index plotted.", "Range"),
    "mean": _g("Mean", "Center of the distribution.", "Data", unit=AX),
    "measure": _g("Measure", "Which center of the sample is marked.", "Data"),
    "minimum": _g("Minimum", "Smallest value shown.", "Range"),
    "minimum_index": _g("First index", "Smallest index plotted.", "Range"),
    "opacity": _g("Opacity", "How solid it is, from 0 (clear) to 1 (opaque).", "Style", widget="slider"),
    "open_circle": _g("Open circle", "Draw a hollow marker to show the value is not attained.", "Options"),
    "operation": _g("Check", "What is verified about the expression.", "Check",
                    optionLabels={"equivalent": "Equals the expected expression", "derivative": "Its derivative is the expected expression",
                                  "antiderivative": "Its antiderivative is the expected expression", "limit": "Its limit is the expected value"}),
    "orientation": _g("Orientation", "Direction of the line.", "Options"),
    "origin": _g("Origin", "Point the arrows start from, in scene coordinates.", "Position", unit=U),
    "other_color": _g("Second color", "Color of the second set of vertices.", "Style"),
    "outer_radius": _g("Outer radius", "Radius of the outer edge.", "Shape", unit=U),
    "phase": _g("Phase", "Starting phase of the oscillation; 0 starts at the largest displacement.", "Physics", unit="rad", widget="angle"),
    "phi_degrees": _g("Tilt (phi)", "Angle down from the vertical z-axis: 0 looks straight down, 90 looks from the side.", "Camera", unit="°"),
    "pieces": _g("Fade pieces separately", "Crossfade matching sub-objects one by one instead of the object as a whole.", "Options"),
    "pixel_height": _g("Pixel height", "Height of the output video.", "Output", unit="px"),
    "pixel_width": _g("Pixel width", "Width of the output video.", "Output", unit="px"),
    "plane": _g("Plane", "Coordinate plane used.", "Options", optionLabels={"xy": "XY", "xz": "XZ", "yz": "YZ"}),
    "point": _g("Limit point", "Value that x approaches.", "Check"),
    "point:vector": _g("Pivot", "Point the change is made about, in scene coordinates.", "Position", unit=U),
    "point:vector3": _g("Position", "(x, y, z) in the axes' coordinates.", "Position", unit=AX),
    "points": _g("Points", "Number of outer points on the star.", "Shape"),
    "points:matrix": _g("Data points", "One (x, y) pair per row, in the axes' units.", "Data", unit=AX, columnLabels=["x", "y"]),
    "points:vector_list": _g("Control points", "Points that shape the curve, in order, in scene coordinates.", "Shape", unit=U),
    "polar_degrees": _g("Polar cutoff", "How far down from the top the shell extends; 180 is a full sphere.", "Shape", unit="°"),
    "position": _g("Position", "Where the readout is placed, in scene coordinates.", "Position", unit=U),
    "precision": _g("Decimal places", "Digits shown after the decimal point.", "Options"),
    "quantity": _g("Quantity", "Which quantity is plotted against time.", "Physics"),
    "radii": _g("Radii", "Radius along x, y and z. Equal values give a sphere.", "Shape", unit=U),
    "radius": _g("Radius", "Distance from the center to the edge.", "Shape", unit=U),
    "radius_expression": _g("Radius r(θ)", f"Radius as a function of the angle theta, in radians. {_FUNCTIONS}", "Math"),
    "radius_max": _g("Largest radius", "Radius of the outermost circle.", "Range"),
    "radius_step": _g("Circle spacing", "Distance between neighbouring circles.", "Range"),
    "rate": _g("Rate k", "Growth rate k in y′ = k·y. Negative values decay.", "Math"),
    "resolution": _g("Resolution", "Mesh segments in each direction; higher is smoother and slower to render.", "Options"),
    "rest_length": _g("Rest length", "Length of the spring when it is neither stretched nor compressed.", "Shape", unit=U),
    "restrict_interval": _g("Restrict to interval", "Only check the claim for x inside the interval.", "Check"),
    "right": _g("Right bound", "x-value where the region ends.", "Range", unit=AX),
    "right_value": _g("Right value", "y-value approached from the right; drawn as an open circle.", "Math", unit=AX),
    "ring_radius": _g("Ring radius", "Distance from the center of the torus to the center of its tube.", "Shape", unit=U),
    "ripples": _g("Ripples", "Number of wave crests that pass through the object.", "Options"),
    "roll_degrees": _g("Roll", "Rotation of the view about the camera's line of sight.", "Camera", unit="°"),
    "root_vertex": _g("Root vertex", "Number of the vertex placed at the top of the tree.", "Data"),
    "route": _g("Route", "Vertex numbers in the order they are visited.", "Data"),
    "row": _g("Row", "Row of the entry to frame; 0 is the first row.", "Data"),
    "rows": _g("Rows", "Number of sample points across the y range.", "Data"),
    "sample": _g("Sample point", "Where on each rectangle's base the height is read.", "Math",
                 optionLabels={"left": "Left edge", "right": "Right edge", "center": "Midpoint"}),
    "samples": _g("Samples", "Observed values.", "Data"),
    "samples:integer": _g("Samples", "Number of points used to trace the boundary; higher is smoother.", "Options"),
    "scale": _g("Scale", "Scene units drawn per unit of the quantity. Lower it for large values.", "Shape"),
    "second_factor": _g("Second coefficient", "Number the second vector is multiplied by.", "Math"),
    "seconds": _g("Time interval", "How long the force acts.", "Physics", unit="s"),
    "segment_length": _g("Segment length", "Length of each slope segment.", "Shape", unit=AX),
    "series": _g("Series", "One row per series, one column per category.", "Data"),
    "show_perpendicular": _g("Show perpendicular", "Also draw the component perpendicular to the direction.", "Options"),
    "show_points": _g("Show points", "Mark each data point with a dot.", "Options"),
    "show_vertex_numbers": _g("Show vertex numbers", "Write each vertex's number inside it.", "Options"),
    "side": _g("Side length", "Length of each side.", "Shape", unit=U),
    "sides": _g("Sides", "Number of sides.", "Shape"),
    "sigma": _g("Standard deviation", "Spread of the distribution.", "Data", unit=AX),
    "size": _g("Size", "Radius of the layout.", "Shape", unit=U),
    "spacing": _g("Dot spacing", "Vertical distance between stacked dots, in the y-axis units.", "Shape", unit=AX),
    "speed": _g("Speed", "Speed of the object.", "Physics", unit="m/s"),
    "spring_constant": _g("Spring constant", "Stiffness k of the spring.", "Physics", unit="N/m"),
    "start": _g("Start", "Start point in scene coordinates.", "Position", unit=U),
    "start:vector3": _g("Start", "Start point in the axes' coordinates (x, y, z).", "Position", unit=AX),
    "start_angle": _g("Start angle", "Angle where it begins, anticlockwise from the positive x-axis.", "Shape", unit="rad", widget="angle"),
    "start_color": _g("Start color", "Color at the start of the gradient.", "Style"),
    "start_vertex": _g("Start vertex", "Number of the vertex where the search starts.", "Data"),
    "stroke_width": _g("Outline width", "Thickness of the outline while it is drawn.", "Style"),
    "t_max": _g("t maximum", "Value of the parameter where the curve ends.", "Range"),
    "t_min": _g("t minimum", "Value of the parameter where the curve starts.", "Range"),
    "target_value": _g("Target value", "Value the tracker reaches at the end of the timeline event.", "Math"),
    "term_index": _g("Term", "Which term to use; 0 is the first term.", "Content"),
    "terms": _g("Terms", "Number of odd harmonics added together.", "Math"),
    "terms:text_list": _g("Terms", "Formula parts in order. Each part can be matched, moved and highlighted on its own.", "Content"),
    "tex": _g("Formula", "LaTeX math, without $ signs.", "Content"),
    "text": _g("Text", "Text to show.", "Content"),
    "theta_degrees": _g("Orbit (theta)", "Rotation of the camera around the vertical z-axis.", "Camera", unit="°"),
    "theta_max": _g("θ maximum", "Angle where the curve ends.", "Range", unit="rad", widget="angle"),
    "theta_min": _g("θ minimum", "Angle where the curve starts.", "Range", unit="rad", widget="angle"),
    "thickness": _g("Thickness", "Thickness of the line.", "Style", unit=U),
    "threshold": _g("Threshold", "The region is shaded where the expression is below this value.", "Math"),
    "time": _g("Time", "Physical time at which the position is checked.", "Check", unit="s"),
    "tolerance": _g("Tolerance", "Largest allowed distance from the expected position.", "Check", unit="m"),
    "top": _g("Top", "y-value of the upper edge.", "Range", unit=AX),
    "trail_seconds": _g("Trail length", "Seconds of path kept behind the object; 0 keeps the whole path.", "Options", unit="s"),
    "trapezoids": _g("Trapezoids", "Number of equal-width trapezoids.", "Math"),
    "tube_radius": _g("Tube radius", "Radius of the tube itself.", "Shape", unit=U),
    "u_expression": _g("Horizontal component", f"x-component of the field as a function of x and y. {_FUNCTIONS}", "Math"),
    "u_max": _g("u maximum", "Upper end of the u range.", "Range"),
    "u_min": _g("u minimum", "Lower end of the u range.", "Range"),
    "upper": _g("Upper curve", f"Function of x that bounds the region from above. {_FUNCTIONS}", "Math"),
    "v_expression": _g("Vertical component", f"y-component of the field as a function of x and y. {_FUNCTIONS}", "Math"),
    "v_max": _g("v maximum", "Upper end of the v range.", "Range"),
    "v_min": _g("v minimum", "Lower end of the v range.", "Range"),
    "value": _g("Value", "Number to show.", "Content"),
    "values": _g("Values", "One number per item, in order.", "Data"),
    "velocity_scale": _g("Velocity scale", "Scene units drawn per m/s. Lower it for fast objects.", "Shape", unit="units per m/s"),
    "vertex_color": _g("Vertex color", "Color of the vertices.", "Style"),
    "vertex_count": _g("Vertices", "Number of vertices. They are numbered from 1.", "Data"),
    "vertices": _g("Vertices", "Corners in order, in scene coordinates.", "Shape", unit=U),
    "vertices:matrix": _g("Vertices", "Corners in order, one (x, y, z) per row, in the axes' coordinates.", "Shape", unit=AX, columnLabels=["x", "y", "z"]),
    "vertices:number_list": _g("Vertices", "Numbers of the vertices to ring.", "Data"),
    "virtual_time": _g("Flow time", "How long each line follows the flow; larger values give longer lines.", "Options"),
    "vx": _g("Velocity x", "Horizontal starting velocity. Used when no Velocity block is connected.", "Physics", unit="m/s"),
    "vy": _g("Velocity y", "Vertical starting velocity. Used when no Velocity block is connected.", "Physics", unit="m/s"),
    "weights": _g("Weights", "Optional weight per edge, in the same order as Edges. Leave empty for an unweighted network.", "Data"),
    "width": _g("Width", "Horizontal size.", "Shape", unit=U),
    "x": _g("x", "Horizontal position in scene coordinates.", "Position", unit=U),
    "x0": _g("Start x", "Horizontal starting position. Used when no Position block is connected.", "Physics", unit="m"),
    "x_color": _g("x step color", "Color of the step along x.", "Style"),
    "x_expression": _g("x(t)", f"x-coordinate as a function of the parameter, written as x. {_FUNCTIONS}", "Math"),
    "x_expression:expression2d": _g("New x", f"New x-coordinate of each point, as a function of its x and y. {_FUNCTIONS}", "Math"),
    "x_expression:expression_t": _g("x(t)", f"x-coordinate as a function of t. {_FUNCTIONS}", "Math"),
    "x_expression:expression_uv": _g("x(u, v)", f"x-coordinate as a function of u and v. {_FUNCTIONS}", "Math"),
    "x_label": _g("x-axis label", "Text placed at the end of the x-axis.", "Content"),
    "x_length": _g("x-axis length", "Length of the x-axis on screen.", "Shape", unit=U),
    "x_max": _g("x maximum", "Upper end of the x range.", "Range"),
    "x_min": _g("x minimum", "Lower end of the x range.", "Range"),
    "y": _g("y", "Vertical position in scene coordinates.", "Position", unit=U),
    "y0": _g("Start y", "Vertical starting position. Used when no Position block is connected.", "Physics", unit="m"),
    "y_color": _g("y step color", "Color of the step along y.", "Style"),
    "y_expression": _g("y(t)", f"y-coordinate as a function of the parameter, written as x. {_FUNCTIONS}", "Math"),
    "y_expression:expression2d": _g("New y", f"New y-coordinate of each point, as a function of its x and y. {_FUNCTIONS}", "Math"),
    "y_expression:expression_t": _g("y(t)", f"y-coordinate as a function of t. {_FUNCTIONS}", "Math"),
    "y_expression:expression_uv": _g("y(u, v)", f"y-coordinate as a function of u and v. {_FUNCTIONS}", "Math"),
    "y_label": _g("y-axis label", "Text placed at the end of the y-axis.", "Content"),
    "y_length": _g("y-axis length", "Length of the y-axis on screen.", "Shape", unit=U),
    "y_max": _g("y maximum", "Upper end of the y range.", "Range"),
    "y_min": _g("y minimum", "Lower end of the y range.", "Range"),
    "z": _g("Depth", "Position along the axis that points out of the screen.", "Position", unit=U),
    "z_color": _g("z step color", "Color of the step along z.", "Style"),
    "z_expression:expression_t": _g("z(t)", f"z-coordinate as a function of t. {_FUNCTIONS}", "Math"),
    "z_expression:expression_uv": _g("z(u, v)", f"z-coordinate as a function of u and v. {_FUNCTIONS}", "Math"),
    "z_index": _g("Layer", "Drawing order. Objects on higher layers are drawn on top.", "Style"),
    "z_length": _g("z-axis length", "Length of the z-axis on screen.", "Shape", unit=U),
    "z_max": _g("z maximum", "Upper end of the z range.", "Range"),
    "z_min": _g("z minimum", "Lower end of the z range.", "Range"),
    "zoom": _g("Zoom", "Magnification; 1 is the default view.", "Camera"),
}

# Node-card summaries prefer parameters from these groups, in this order.
_SUMMARY_GROUPS = ("Content", "Math", "Data", "Physics", "Shape", "Check", "Position", "Range", "Camera", "Output", "Options")

ICON_BY_CATEGORY = {
    "Scene": "scene", "Geometry": "polygon", "Plotting & Calculus": "function", "Text": "text",
    "Algebra": "matrix", "Trackers": "tracker", "Physics": "force", "Animation": "reveal", "Control": "sequence",
    "Layout & Styling": "arrange", "Statistics & Data": "histogram", "Discrete Math & Networks": "network", "3D & Camera": "cube",
}

ICON_BY_SUBCATEGORY = {
    "Paths & Constructions": "path", "Typography": "annotation", "Equation Terms": "terms", "Calculus": "function",
    "Data Plots": "bars", "Coordinate Systems": "axes", "3D Calculus": "surface", "Distributions": "histogram",
    "Paired Data": "scatter", "Categorical Charts": "bars", "Summary Markers": "box-plot", "Graph Structures": "network",
    "Traversal": "route", "Graph Properties": "network", "Annotations": "label", "3D Coordinates": "axes", "Solids": "cube",
    "Curves & Surfaces": "surface", "Camera": "camera", "Values": "value", "Vector Diagrams": "vector", "Subspaces": "plane",
    "Linear Maps": "transform", "Matrix Operations": "matrix", "Sequencing": "sequence", "Reveals": "reveal", "Emphasis": "emphasis",
    "Transforms": "transform", "Reactive Calculus": "tracker", "Reactive Geometry": "tracker", "Live Readouts": "readout",
    "Motion Paths": "motion", "Tracker Values": "value", "Forces and Work": "force", "Momentum and Energy": "energy",
    "Motion and Oscillation": "motion", "Basis and Transformations": "grid", "Math Transforms": "transform",
    "Linear Transformations": "transform", "Trackers": "tracker",
}

ICON_BY_ID = {
    "scene.create": "scene", "scene.configure_camera": "camera", "scene.set_background": "background",
    "scene.configure_resolution": "resolution", "scene.set_frame_rate": "frame-rate",
    "geometry.circle": "circle", "geometry.square": "square", "geometry.rectangle": "rectangle", "geometry.triangle": "triangle",
    "geometry.polygon": "polygon", "geometry.line": "line", "geometry.arrow": "arrow", "geometry.vector": "vector",
    "geometry.dot": "dot", "geometry.axes": "axes", "geometry.number_plane": "grid", "geometry.function_graph": "function",
    "geometry.ellipse": "ellipse", "geometry.arc": "arc", "geometry.regular_polygon": "polygon", "geometry.star": "star",
    "geometry.brace": "brace", "geometry.surrounding_rectangle": "frame", "geometry.group": "group",
    "geometry.angle_marker": "angle", "geometry.right_angle_marker": "angle", "geometry.dashed_line": "dashed",
    "geometry.dashed_arrow": "dashed", "geometry.curved_arrow": "curve", "geometry.curved_double_arrow": "curve",
    "geometry.tangent_line": "tangent", "geometry.secant_line": "line", "geometry.tangent_marker": "tangent",
    "geometry.cubic_bezier": "curve", "geometry.quadratic_bezier": "curve", "geometry.arc_between_points": "arc",
    "geometry.annulus": "ring", "geometry.sector": "sector", "geometry.annular_sector": "sector", "geometry.smooth_path": "path",
    "geometry.boolean_union": "combine", "geometry.boolean_intersection": "combine", "geometry.boolean_difference": "combine",
    "geometry.boolean_exclusion": "combine", "geometry.double_arrow": "arrow", "geometry.endpoint_brace": "brace",
    "typography.text": "text", "typography.formula": "formula", "typography.math_terms": "terms",
    "typography.bullet_list": "list", "typography.code": "code", "typography.decimal_number": "number", "typography.integer": "number",
    "typography.table": "table", "typography.mobject_table": "table", "typography.legend": "legend", "typography.title": "text",
    "typography.caption": "text", "typography.paragraph": "text", "typography.markup_text": "text",
    "typography.formula_substitution": "formula", "typography.boxed_term": "frame", "typography.highlight_term": "highlight",
    "typography.select_tex_part": "terms", "typography.brace_label": "brace", "typography.axis_labels": "label",
    "typography.coordinate_label": "marker", "typography.point_label": "label", "typography.line_label": "label",
    "typography.number_line_labels": "number-line", "typography.matrix_entry_label": "matrix",
    "typography.overline": "line", "typography.underline": "line",
    "algebra.matrix": "matrix", "algebra.basis_scene": "grid",
    "layout.arrange": "arrange", "layout.arrange_grid": "grid", "layout.next_to": "arrange", "layout.align_to": "align",
    "layout.to_edge": "edge", "layout.to_corner": "edge", "layout.center": "align", "layout.match_width": "resize",
    "layout.match_height": "resize", "layout.match_x": "align", "layout.match_y": "align", "layout.fit_frame": "resize",
    "layout.set_fill": "style", "layout.set_stroke": "style", "layout.set_color": "style", "layout.set_opacity": "style",
    "layout.set_z_index": "layer", "layout.set_depth": "layer", "layout.set_shade_in_3d": "style", "layout.set_sheen": "style",
    "layout.copy_object": "copy", "layout.reverse_points": "path", "layout.flip": "flip", "layout.stretch": "resize",
    "layout.stretch_to_width": "resize", "layout.stretch_to_height": "resize", "layout.rotate_about_point": "rotate",
    "layout.scale_about_point": "scale", "layout.set_color_gradient": "style",
    "plot.area_between_curves": "area", "plot.integral_area": "area", "plot.interval": "area", "plot.riemann_rectangles": "bars",
    "plot.trapezoid_rule": "area", "plot.bar_plot": "bars", "plot.discrete_plot": "series", "plot.complex_plane": "plane",
    "plot.number_line": "number-line", "plot.number_line_point": "marker", "plot.polar_plane": "polar", "plot.polar_curve": "polar",
    "plot.polar_area": "polar", "plot.contour_lines": "contour", "plot.level_curves": "contour", "plot.implicit_curve": "contour",
    "plot.parametric_implicit": "contour", "plot.slope_field": "field", "plot.vector_field": "field", "plot.stream_lines": "field",
    "plot.tangent_at_x": "tangent", "plot.tangent_slope_group": "tangent", "plot.secant_slope_group": "tangent",
    "plot.derivative_tangent_pair": "tangent", "plot.asymptote": "dashed", "plot.limit_marker": "marker",
    "plot.discontinuity_marker": "marker", "plot.parametric_curve": "curve", "plot.volume_of_revolution": "surface",
    "statistics.histogram": "histogram", "statistics.scatter_plot": "scatter", "statistics.line_plot": "series",
    "statistics.regression_line": "trend", "statistics.residual_plot": "scatter", "statistics.correlation": "number",
    "statistics.error_bars": "scatter", "statistics.stem_plot": "series", "statistics.ecdf": "series",
    "statistics.cumulative_frequency": "series", "statistics.dot_plot": "scatter", "statistics.frequency_table": "table",
    "statistics.normal_curve": "function", "statistics.std_band": "area", "statistics.bar_chart": "bars",
    "statistics.stacked_bar": "bars", "statistics.pie_chart": "pie", "statistics.center_marker": "marker",
    "statistics.quartile_markers": "marker", "statistics.iqr_bracket": "brace", "statistics.box_plot": "box-plot",
    "network.graph": "network", "network.directed_edges": "network", "network.tree": "tree", "network.adjacency_matrix": "matrix",
    "network.adjacency_list": "list", "network.highlight_vertices": "highlight", "network.highlight_edges": "highlight",
    "network.connected_components": "highlight", "network.bipartition": "highlight", "network.cycle_highlight": "highlight",
    "three_d.point": "dot", "three_d.line": "line", "three_d.vector": "vector", "three_d.vector_components": "vector",
    "three_d.coordinate_grid": "grid", "three_d.project_point": "marker", "three_d.polygon_face": "polygon",
    "three_d.rectangular_prism": "cube", "three_d.sphere": "sphere", "three_d.cone": "cone", "three_d.cylinder": "cylinder",
    "three_d.torus": "torus", "three_d.parametric_curve": "curve", "three_d.curve_label": "label", "three_d.tangent_plane": "plane",
    "three_d.surface_mesh": "grid",
    "algebra.vector_value": "value", "algebra.matrix_value": "value", "algebra.angle_between": "angle",
    "algebra.dot_product": "number", "algebra.vector_magnitude": "number",
    "animation.create": "reveal", "animation.write": "reveal", "animation.fade_in": "reveal", "animation.grow": "reveal",
    "animation.fade_out": "hide", "animation.uncreate": "hide", "animation.shrink_to_center": "hide",
    "animation.rotate": "rotate", "animation.scale": "scale", "animation.shift": "move", "animation.move_to": "move",
    "animation.move_along_path": "motion", "animation.indicate": "emphasis", "animation.wiggle": "emphasis",
    "animation.flash": "emphasis", "animation.circumscribe": "emphasis", "animation.transform": "transform",
    "animation.replacement_transform": "transform", "animation.transform_matching_tex": "transform",
    "animation.apply_matrix": "matrix", "animation.animate_tracker": "tracker", "animation.wait": "wait",
    "animation.move_to_target": "move", "animation.swap_positions": "move", "animation.animate_style": "style",
    "control.delay": "wait", "control.sequence": "sequence", "control.parallel": "sequence", "control.repeat": "repeat",
    "control.verify_expression": "verify", "control.verify_point": "verify", "control.verify_tangent": "verify",
    "control.verify_matrix": "verify", "control.verify_force": "verify", "control.verify_path_position": "verify",
    "reactive.scalar_tracker": "tracker", "reactive.point_on_graph": "dot", "reactive.secant_line": "line",
    "reactive.tangent_line": "tangent", "reactive.area_under_curve": "area", "reactive.riemann_rectangles": "bars",
    "reactive.function_curve": "function", "reactive.angle_marker": "angle", "reactive.redraw_arrow": "arrow",
    "reactive.redraw_circle": "circle", "reactive.vector_from_trackers": "vector", "reactive.follow_object": "label",
    "reactive.orbit_path": "arc", "reactive.parametric_point": "dot", "reactive.trace_path": "path",
    "reactive.interpolate_point": "dot", "reactive.slider_dot": "number-line",
    "physics.projectile_path": "projectile", "physics.projectile_measures": "projectile", "physics.position": "value",
    "physics.velocity": "value", "physics.acceleration": "value", "physics.gravity": "value", "physics.force": "force",
    "physics.mass": "mass", "physics.force_to_acceleration": "value", "physics.kinematic_path": "motion",
    "physics.oscillation_path": "spring", "physics.spring_path": "spring", "physics.spring_mass_diagram": "spring",
    "physics.pendulum": "pendulum", "physics.collision_diagram": "collision", "physics.kinematics_time_plot": "series",
    "physics.energy_bar_chart": "bars", "physics.momentum": "value", "physics.impulse": "value",
    "physics.impulse_to_velocity": "value", "physics.kinetic_energy": "energy", "physics.potential_energy": "energy",
    "physics.net_force": "force", "physics.inclined_plane": "triangle", "physics.centripetal_diagram": "circle",
}


def _option_label(option: str) -> str:
    return option.replace("_", " ").capitalize()


def _default_widget(spec: dict[str, Any]) -> str:
    kind = "expression" if spec["type"].startswith("expression") else spec["type"]
    return WIDGETS_BY_TYPE[kind][0]


def _step(spec: dict[str, Any]) -> float | int | None:
    if spec["type"] == "integer":
        return 1
    if spec["type"] != "number":
        return None
    if "min" in spec and "max" in spec:
        span = spec["max"] - spec["min"]
        return 0.01 if span <= 1 else 0.05 if span <= 5 else 0.1
    return 0.1


def _resolve_parameter(name: str, spec: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    base = GLOSSARY.get(f"{name}:{spec['type']}") or GLOSSARY.get(name) or {}
    resolved: dict[str, Any] = {"widget": _default_widget(spec), **base, **override}
    if (step := _step(spec)) is not None:
        resolved.setdefault("step", step)
    if spec["type"] == "enum":
        labels = {option: _option_label(option) for option in spec["options"]}
        resolved["optionLabels"] = {**labels, **resolved.get("optionLabels", {})}
    if spec["type"].startswith("expression"):
        resolved.setdefault("variables", list(EXPRESSION_VARIABLES[spec["type"]]))
    if resolved["widget"] == "angle":
        resolved.setdefault("unit", "rad")
    return resolved


def _summary(component: dict[str, Any], parameters: dict[str, dict[str, Any]]) -> list[str]:
    ranked = sorted(
        (name for name, spec in component["parameters"].items()
         if spec["type"] not in {"color", "color_list", "boolean"} and parameters[name].get("group") in _SUMMARY_GROUPS),
        key=lambda name: (_SUMMARY_GROUPS.index(parameters[name]["group"]), list(component["parameters"]).index(name)))
    return ranked[:2]


def _port(port: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    resolved = {"typeLabel": PORT_TYPE_LABELS.get(port["type"], port["type"])}
    needs = [CAPABILITY_LABELS.get(item, item) for item in port.get("requiresCapabilities", ())]
    if needs:
        resolved["accepts"] = " and ".join(needs)
    return {**resolved, **override}


# Everyday words that lead to a block although its name, description and tags do not have them. Only the editor's search
# reads them. A block is always found by its Manim name as well, because that is in its ID.
SEARCH_WORDS: dict[str, tuple[str, ...]] = {
    "geometry.function_graph": ("sine wave", "sin cos cosine tangent", "exponential", "logarithm", "line graph", "curve", "quadratic", "draw a formula"),
    "geometry.triangle": ("right triangle", "pythagoras"),
    "geometry.right_angle_marker": ("right triangle", "square corner", "pythagoras"),
    "geometry.regular_polygon": ("pentagon", "hexagon", "octagon"),
    "geometry.boolean_intersection": ("venn diagram",),
    "geometry.ellipse": ("oval",),
    "geometry.square": ("box",),
    "geometry.rectangle": ("box",),
    "typography.text": ("word", "sentence", "heading", "emoji", "write words"),
    "typography.formula": ("fraction", "square root", "power", "symbol", "write math"),
    "typography.decimal_number": ("counter", "digits"),
    "typography.integer": ("counter", "digits"),
    "reactive.decimal_readout": ("counter", "count up", "timer", "clock"),
    "reactive.scalar_tracker": ("counter", "timer", "clock", "variable", "slider", "changing number", "count up"),
    "animation.animate_tracker": ("counter", "timer", "clock", "count up", "change a number"),
    "animation.create": ("show", "appear", "reveal"),
    "animation.write": ("show", "appear", "handwriting"),
    "animation.fade_in": ("show",),
    "animation.fade_out": ("hide", "remove", "vanish"),
    "animation.uncreate": ("hide", "remove", "vanish"),
    "animation.scale": ("bigger", "smaller", "grow", "shrink", "size", "zoom"),
    "animation.shift": ("slide",),
    "animation.move_to": ("slide",),
    "animation.rotate": ("spin",),
    "animation.indicate": ("blink", "attention"),
    "animation.flash": ("blink", "attention"),
    "scene.configure_camera": ("zoom",),
    "layout.set_fill": ("colour",),
    "layout.set_color": ("colour",),
    "layout.set_stroke": ("colour", "border", "line width"),
    "scene.set_background": ("colour",),
    "statistics.bar_chart": ("bar graph", "column chart"),
    "statistics.histogram": ("bar graph",),
    "statistics.line_plot": ("line graph",),
    "statistics.center_marker": ("average",),
    "three_d.cone": ("pyramid",),
}


def build_presentation(component: dict[str, Any], override: dict[str, Any] | None = None) -> dict[str, Any]:
    override = override or {}
    parameter_overrides = override.get("parameters", {})
    parameters = {name: _resolve_parameter(name, spec, parameter_overrides.get(name, {}))
                  for name, spec in component["parameters"].items()}
    used = {item.get("group") for item in parameters.values()}
    port_overrides = override.get("ports", {})
    return {
        "icon": (override.get("icon") or ICON_BY_ID.get(component["id"]) or ICON_BY_SUBCATEGORY.get(component["subcategory"])
                 or ICON_BY_CATEGORY.get(component["category"]) or ""),
        "summary": list(override["summary"]) if "summary" in override else _summary(component, parameters),
        "searchWords": list(SEARCH_WORDS.get(component["id"], ())),
        "groups": [group for group in GROUPS if group in used],
        "parameters": parameters,
        "ports": {
            "inputs": {port["id"]: _port(port, port_overrides.get(port["id"], {})) for port in component["inputs"]},
            "outputs": {port["id"]: _port(port, {}) for port in component["outputs"]},
        },
    }


def attach(components: list[dict[str, Any]], overrides: dict[str, dict[str, Any]]) -> None:
    unknown = sorted(set(overrides) - {component["id"] for component in components})
    if unknown:
        raise ValueError(f"Presentation overrides name unregistered blocks: {', '.join(unknown)}")
    for component in components:
        component["presentation"] = build_presentation(component, overrides.get(component["id"]))


def presentation_issues(components: list[dict[str, Any]]) -> list[str]:
    """Everything that would leave a block badly presented in the editor. Empty means the catalog is releasable."""
    issues: list[str] = []
    for component in components:
        block = component["id"]
        presentation = component.get("presentation")
        if presentation is None:
            issues.append(f"{block}: no presentation")
            continue
        if presentation["icon"] not in ICONS:
            issues.append(f"{block}: icon '{presentation['icon']}' is not in the icon vocabulary")
        names = set(component["parameters"])
        inputs = {port["id"] for port in component["inputs"]}
        extra = sorted(set(presentation["parameters"]) - names)
        if extra:
            issues.append(f"{block}: presentation for unknown parameter(s) {', '.join(extra)}")
        if len(presentation["summary"]) > 3 or not set(presentation["summary"]) <= names:
            issues.append(f"{block}: summary must name up to three of its own parameters")
        for name, spec in component["parameters"].items():
            item = presentation["parameters"].get(name, {})
            where = f"{block}.{name}"
            label, text = item.get("label", ""), item.get("help", "")
            if not label or len(label) > 28:
                issues.append(f"{where}: needs a label of at most 28 characters")
            if len(text) < 12 or not text.endswith("."):
                issues.append(f"{where}: needs a help sentence")
            if item.get("group") not in GROUPS:
                issues.append(f"{where}: group '{item.get('group')}' is not a known group")
            kind = "expression" if spec["type"].startswith("expression") else spec["type"]
            if item.get("widget") not in WIDGETS_BY_TYPE[kind]:
                issues.append(f"{where}: widget '{item.get('widget')}' does not fit type {spec['type']}")
            if item.get("widget") == "slider" and not ("min" in spec and "max" in spec):
                issues.append(f"{where}: a slider needs both a minimum and a maximum")
            if spec["type"] == "enum" and set(item.get("optionLabels", {})) != set(spec["options"]):
                issues.append(f"{where}: option labels must cover exactly its options")
            for labels_key, size in (("axisLabels", {"vector": 2, "vector3": 3, "vector_list": 2}.get(spec["type"])),):
                if labels_key in item and len(item[labels_key]) != size:
                    issues.append(f"{where}: {labels_key} must have {size} entries")
            condition = item.get("visibleWhen")
            if condition is not None:
                if "parameter" in condition:
                    if condition["parameter"] not in names or not isinstance(condition.get("equals"), list):
                        issues.append(f"{where}: visibleWhen names a missing parameter or has no 'equals' list")
                elif condition.get("inputConnected") not in inputs or not isinstance(condition.get("is"), bool):
                    issues.append(f"{where}: visibleWhen names a missing input port")
    return issues
