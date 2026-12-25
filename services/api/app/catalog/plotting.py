from __future__ import annotations

"""Typed definitions for plots, calculus constructions, and coordinate systems."""

from typing import Any

from .builders import COLOR, _node, _p, _port

AXES_INPUT = [_port("axes", "Coordinate System", "mobject", required=True,
                    requires_capabilities=["coordinate_system"])]
POLAR_INPUT = [_port("plane", "Polar Coordinate System", "mobject", required=True,
                     requires_capabilities=["polar_coordinate_system"])]
NUMBER_LINE_INPUT = [_port("line", "Number Line", "mobject", required=True,
                           requires_capabilities=["number_line"])]


def _plot(component_id: str, name: str, description: str, kind: str,
          parameters: dict[str, Any], inputs: list[dict[str, Any]] | None = AXES_INPUT,
          tags: list[str] | None = None, subcategory: str = "Calculus",
          outputs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return _node(component_id, name, "Plotting & Calculus", description, kind, parameters,
                 inputs=inputs, outputs=outputs, tags=tags, subcategory=subcategory)


_RANGE = {
    "x_min": _p("number", -4, min=-20, max=-0.01),
    "x_max": _p("number", 4, min=0.01, max=20),
}
_RANGE_2D = {
    **_RANGE,
    "y_min": _p("number", -3, min=-20, max=-0.01),
    "y_max": _p("number", 3, min=0.01, max=20),
}
_COLOR = COLOR
_EXPR = _p("expression", "x**2", max_length=120)
_EXPR_2D = _p("expression2d", "x**2 + y**2", max_length=120)


PLOTTING_COMPONENTS = [
    _plot("plot.area_between_curves", "Area Between Curves", "Shade the signed region between two function graphs over a chosen interval.", "plot_area_between_curves",
          {"upper": _EXPR, "lower": _p("expression", "x", max_length=120), **_RANGE,
           "fill_opacity": _p("number", 0.35, min=0.05, max=1), "color": _COLOR}, tags=["integral", "between", "area"]),
    _plot("plot.asymptote", "Asymptote", "Draw a dashed vertical or horizontal asymptote on a coordinate system.", "plot_asymptote",
          {"orientation": _p("enum", "vertical", options=["vertical", "horizontal"]), "value": _p("number", 1, min=-20, max=20), "extent": _p("number", 3, min=0.5, max=12), "color": _COLOR}, tags=["asymptote", "limit", "graph"]),
    _plot("plot.bar_plot", "Function Bar Plot", "Show discrete function values as bars positioned in a coordinate system.", "plot_bar_plot",
          {"values": _p("number_list", [1, 3, 2, 4], min_items=1, max_items=16, min_value=0, max_value=20),
           "labels": _p("text_list", ["A", "B", "C", "D"], min_items=1, max_items=16, max_length=24), "color": _COLOR}, tags=["bars", "discrete", "function"], subcategory="Data Plots"),
    _plot("plot.complex_plane", "Complex Plane", "Create a complex coordinate plane with configurable real and imaginary ranges.", "plot_complex_plane",
          {**_RANGE_2D, "color": _COLOR}, inputs=[], tags=["complex", "coordinates", "plane"], subcategory="Coordinate Systems",
          outputs=[_port("object", "Complex Coordinate System", "mobject", capabilities=["coordinate_system", "complex_coordinate_system"])]),
    _plot("plot.contour_lines", "Contour Lines", "Draw unlabelled implicit contours at selected levels of a two-variable function.", "plot_contour_lines",
          {"expression": _EXPR_2D, "levels": _p("number_list", [-1, 0, 1], min_items=1, max_items=8, min_value=-50, max_value=50), **_RANGE_2D, "color": _COLOR}, tags=["contour", "level sets", "multivariable"]),
    _plot("plot.derivative_graph", "Derivative Graph", "Approximate and plot a function's derivative using bounded central differences.", "plot_derivative_graph",
          {"expression": _EXPR, **_RANGE, "delta": _p("number", 0.02, min=0.001, max=0.2), "color": _COLOR}, tags=["derivative", "calculus", "slope"]),
    _plot("plot.derivative_tangent_pair", "Derivative and Tangent Pair", "Show a function, its numerical derivative, and a tangent at one selected input.", "plot_derivative_tangent_pair",
          {"expression": _EXPR, **_RANGE, "at_x": _p("number", 1, min=-20, max=20), "delta": _p("number", 0.02, min=0.001, max=0.2), "color": _COLOR}, tags=["derivative", "tangent", "calculus"]),
    _plot("plot.tangent_at_x", "Tangent at x",
          "Draw the exact tangent to a connected Function Graph at a chosen x, in that graph's axes. "
          "Connect its Tangent Segment and the graph's expression to Verify Tangent Alignment to prove it.", "plot_tangent_at_x",
          {"at_x": _p("number", 1, min=-20, max=20), "half_width": _p("number", 1.5, min=0.1, max=20), "color": _COLOR},
          inputs=[_port("graph", "Function Graph", "mobject", required=True, requires_capabilities=["function_graph"]), *AXES_INPUT],
          outputs=[_port("object", "Object", "mobject"), _port("line", "Tangent Segment", "tangent_segment")],
          tags=["tangent", "tangent line", "derivative", "slope", "point of tangency", "calculus"]),
    _plot("plot.differential_solution", "Differential Equation Solution", "Plot the analytic solution to y' = k y for a chosen initial value.", "plot_differential_solution",
          {"initial_value": _p("number", 1, min=-20, max=20), "rate": _p("number", 0.5, min=-4, max=4), "initial_x": _p("number", 0, min=-10, max=10), **_RANGE, "color": _COLOR}, tags=["differential equation", "exponential", "solution"]),
    _plot("plot.discontinuity_marker", "Discontinuity Marker", "Mark unequal one-sided values at a selected jump discontinuity.", "plot_discontinuity_marker",
          {"x": _p("number", 0, min=-20, max=20), "left_value": _p("number", 1, min=-20, max=20), "right_value": _p("number", -1, min=-20, max=20), "color": _COLOR}, tags=["jump", "discontinuity", "limits"]),
    _plot("plot.discrete_plot", "Discrete Function Plot", "Plot a finite integer-indexed sequence as points connected by line segments.", "plot_discrete_plot",
          {"expression": _EXPR, "minimum_index": _p("integer", -3, min=-12, max=0), "maximum_index": _p("integer", 3, min=0, max=12), "color": _COLOR}, tags=["sequence", "discrete", "integer inputs"], subcategory="Data Plots"),
    _plot("plot.fourier_series", "Fourier Series Approximation", "Plot a bounded odd-harmonic Fourier approximation of a square wave.", "plot_fourier_series",
          {**_RANGE, "terms": _p("integer", 5, min=1, max=16), "color": _COLOR}, tags=["fourier", "series", "periodic"]),
    _plot("plot.implicit_curve", "Implicit Curve", "Draw the zero contour of a function of x and y.", "plot_implicit_curve",
          {"expression": _EXPR_2D, **_RANGE_2D, "color": _COLOR}, tags=["implicit", "multivariable", "contour"]),
    _plot("plot.integral_area", "Area Under Curve", "Shade the area between a function graph and the x-axis over a chosen interval.", "plot_integral_area",
          {"expression": _EXPR, "left": _p("number", 0, min=-20, max=20), "right": _p("number", 2, min=-20, max=20), "fill_opacity": _p("number", 0.35, min=0.05, max=1), "color": _COLOR}, tags=["integral", "area", "definite integral"]),
    _plot("plot.interval", "Interval Highlight", "Shade a bounded rectangular region between two x-values on the axes.", "plot_interval",
          {"left": _p("number", -1, min=-20, max=20), "right": _p("number", 1, min=-20, max=20), "bottom": _p("number", -1, min=-20, max=20), "top": _p("number", 1, min=-20, max=20), "fill_opacity": _p("number", 0.2, min=0.05, max=1), "color": _COLOR}, tags=["interval", "highlight", "region"]),
    _plot("plot.level_curves", "Labeled Level Curves", "Draw selected implicit contours and label each level.", "plot_level_curves",
          {"expression": _EXPR_2D, "levels": _p("number_list", [1, 4, 9], min_items=1, max_items=8, min_value=-50, max_value=50), **_RANGE_2D, "color": _COLOR}, tags=["level curves", "labels", "multivariable"]),
    _plot("plot.limit_marker", "Limit Marker", "Mark a limiting coordinate with a dashed guide and a point marker.", "plot_limit_marker",
          {"x": _p("number", 1, min=-20, max=20), "y": _p("number", 1, min=-20, max=20), "open_circle": _p("boolean", True), "color": _COLOR}, tags=["limit", "point", "guide"]),
    _plot("plot.number_line", "Number Line", "Create a one-dimensional number line with bounded range and scene length.", "plot_number_line",
          {"minimum": _p("number", -5, min=-20, max=0), "maximum": _p("number", 5, min=0, max=20), "length": _p("number", 10, min=2, max=18), "color": _COLOR},
          inputs=[], tags=["number line", "real numbers", "coordinate system"], subcategory="Coordinate Systems",
          outputs=[_port("object", "Number Line", "mobject", capabilities=["number_line"])]),
    _plot("plot.number_line_point", "Number Line Point", "Place a labeled point at a numeric value on a connected number line.", "plot_number_line_point",
          {"value": _p("number", 2, min=-20, max=20), "label": _p("text", "a", max_length=24), "color": _COLOR},
          inputs=NUMBER_LINE_INPUT, tags=["number line", "point", "real numbers"], subcategory="Coordinate Systems"),
    _plot("plot.parametric_curve", "Parametric Curve", "Plot x(t) and y(t) over a bounded parameter interval.", "plot_parametric_curve",
          {"x_expression": _p("expression", "2*cos(x)", max_length=120), "y_expression": _p("expression", "sin(x)", max_length=120), "t_min": _p("number", 0, min=-20, max=20), "t_max": _p("number", 6.28, min=-20, max=20), "color": _COLOR}, tags=["parametric", "curve", "parameter"]),
    _plot("plot.parametric_implicit", "Implicit Region Boundary", "Shade a sampled region where a two-variable expression is below a threshold.", "plot_implicit_region",
          {"expression": _EXPR_2D, "threshold": _p("number", 1, min=-50, max=50), "columns": _p("integer", 12, min=4, max=28), "rows": _p("integer", 8, min=4, max=24), **_RANGE_2D, "color": _COLOR}, tags=["inequality", "region", "implicit"]),
    _plot("plot.polar_area", "Polar Area Region", "Shade the region swept by a radius function over a bounded angle interval.", "plot_polar_area",
          {"radius_expression": _p("expression_theta", "1 + 0.5*cos(theta)", max_length=120), "theta_min": _p("number", 0, min=-12.56, max=12.56), "theta_max": _p("number", 3.14, min=-12.56, max=12.56), "samples": _p("integer", 48, min=12, max=120), "color": _COLOR},
          inputs=POLAR_INPUT, tags=["polar", "integral", "area"]),
    _plot("plot.polar_curve", "Polar Curve", "Plot a radius function r(theta) on a connected polar plane.", "plot_polar_curve",
          {"radius_expression": _p("expression_theta", "2*cos(theta)", max_length=120), "theta_min": _p("number", 0, min=-12.56, max=12.56), "theta_max": _p("number", 6.28, min=-12.56, max=12.56), "color": _COLOR},
          inputs=POLAR_INPUT, tags=["polar", "curve", "coordinates"]),
    _plot("plot.polar_plane", "Polar Plane", "Create a polar coordinate plane with configurable radial extent and spacing.", "plot_polar_plane",
          {"radius_max": _p("number", 5, min=1, max=12), "radius_step": _p("number", 1, min=0.25, max=3), "color": _COLOR},
          inputs=[], tags=["polar", "coordinates", "plane"], subcategory="Coordinate Systems",
          outputs=[_port("object", "Polar Coordinate System", "mobject", capabilities=["coordinate_system", "polar_coordinate_system"])]),
    _plot("plot.riemann_rectangles", "Riemann Rectangles", "Approximate a signed integral using bounded left, right, or midpoint rectangles.", "plot_riemann_rectangles",
          {"expression": _EXPR, "left": _p("number", 0, min=-20, max=20), "right": _p("number", 2, min=-20, max=20), "dx": _p("number", 0.5, min=0.1, max=2), "sample": _p("enum", "left", options=["left", "right", "center"]), "color": _COLOR}, tags=["riemann", "rectangles", "integral"]),
    _plot("plot.secant_slope_group", "Secant Slope Group", "Show a secant together with its horizontal and vertical rise markers.", "plot_secant_slope_group",
          {"expression": _EXPR, "at_x": _p("number", 0, min=-20, max=20), "delta": _p("number", 0.8, min=0.05, max=3), **_RANGE, "color": _COLOR}, tags=["secant", "slope", "difference quotient"]),
    _plot("plot.slope_field", "Slope Field", "Sample dy/dx across a coordinate grid and draw short tangent-direction segments.", "plot_slope_field",
          {"expression": _EXPR_2D, **_RANGE_2D, "columns": _p("integer", 9, min=3, max=20), "rows": _p("integer", 7, min=3, max=16), "segment_length": _p("number", 0.35, min=0.1, max=0.8), "color": _COLOR}, tags=["slope field", "differential equations", "direction field"]),
    _plot("plot.stream_lines", "Stream Lines", "Trace flow lines for a two-dimensional vector field using Manim's stream-line object.", "plot_stream_lines",
          {"u_expression": _p("expression2d", "-y", max_length=120), "v_expression": _p("expression2d", "x", max_length=120), **_RANGE_2D, "dt": _p("number", 0.1, min=0.03, max=0.25), "virtual_time": _p("number", 2, min=0.5, max=6), "color": _COLOR}, tags=["streamlines", "flow", "vector field"]),
    _plot("plot.tangent_slope_group", "Tangent Slope Group", "Show the local tangent and rise/run guides for a function at one input.", "plot_tangent_slope_group",
          {"expression": _EXPR, "at_x": _p("number", 1, min=-20, max=20), **_RANGE, "color": _COLOR}, tags=["tangent", "slope", "calculus"]),
    _plot("plot.taylor_polynomial", "Taylor Polynomial", "Compare a selected Maclaurin approximation with its source function.", "plot_taylor_polynomial",
          {"function": _p("enum", "exp", options=["exp", "sin", "cos", "geometric"]), "degree": _p("integer", 5, min=1, max=12), **_RANGE, "color": _COLOR}, tags=["taylor", "polynomial", "approximation"]),
    _plot("plot.trapezoid_rule", "Trapezoid Approximation", "Approximate a signed integral with trapezoids under a function graph.", "plot_trapezoid_rule",
          {"expression": _EXPR, "left": _p("number", 0, min=-20, max=20), "right": _p("number", 2, min=-20, max=20), "trapezoids": _p("integer", 6, min=1, max=32), "color": _COLOR}, tags=["trapezoid", "integral", "numerical method"]),
    _plot("plot.vector_field", "Vector Field", "Sample and draw bounded arrows from two component expressions.", "plot_vector_field",
          {"u_expression": _p("expression2d", "-y", max_length=120), "v_expression": _p("expression2d", "x", max_length=120), **_RANGE_2D, "columns": _p("integer", 7, min=3, max=16), "rows": _p("integer", 5, min=3, max=14), "color": _COLOR}, tags=["vector field", "arrows", "multivariable"]),
    _plot("plot.volume_of_revolution", "Volume of Revolution", "Rotate a function profile around the x-axis to form a three-dimensional surface.", "plot_volume_of_revolution",
          {"expression": _EXPR, **_RANGE, "resolution": _p("integer", 12, min=6, max=24), "fill_opacity": _p("number", 0.75, min=0.2, max=1), "color": _COLOR}, tags=["volume", "surface", "revolution"], subcategory="3D Calculus"),
]


PLOTTING_MANIM_SYMBOLS = {
    "plot.area_between_curves": ("Axes.plot", "Axes.get_area"),
    "plot.asymptote": ("DashedLine",),
    "plot.bar_plot": ("Axes.c2p", "Polygon"),
    "plot.complex_plane": ("ComplexPlane",),
    "plot.contour_lines": ("ImplicitFunction",),
    "plot.derivative_graph": ("Axes.plot", "FunctionGraph"),
    "plot.derivative_tangent_pair": ("Axes.plot", "TangentLine"),
    "plot.tangent_at_x": ("Axes.c2p", "Line"),
    "plot.differential_solution": ("Axes.plot",),
    "plot.discontinuity_marker": ("Dot", "Circle", "Line"),
    "plot.discrete_plot": ("Dot", "Line", "Axes.c2p"),
    "plot.fourier_series": ("Axes.plot",),
    "plot.implicit_curve": ("ImplicitFunction",),
    "plot.integral_area": ("Axes.plot", "Axes.get_area"),
    "plot.interval": ("Polygon", "Axes.c2p"),
    "plot.level_curves": ("ImplicitFunction", "Text"),
    "plot.limit_marker": ("DashedLine", "Dot", "Circle"),
    "plot.number_line": ("NumberLine",),
    "plot.number_line_point": ("NumberLine.number_to_point", "Dot", "Text"),
    "plot.parametric_curve": ("ParametricFunction", "CoordinateSystem.c2p"),
    "plot.parametric_implicit": ("Polygon", "CoordinateSystem.c2p"),
    "plot.polar_area": ("PolarPlane.polar_to_point", "Polygon"),
    "plot.polar_curve": ("PolarPlane.polar_to_point", "ParametricFunction"),
    "plot.polar_plane": ("PolarPlane",),
    "plot.riemann_rectangles": ("Axes.plot", "Axes.get_riemann_rectangles"),
    "plot.secant_slope_group": ("Axes.plot", "Axes.get_secant_slope_group"),
    "plot.slope_field": ("Line", "CoordinateSystem.c2p"),
    "plot.stream_lines": ("StreamLines",),
    "plot.tangent_slope_group": ("Axes.plot", "Axes.get_secant_slope_group"),
    "plot.taylor_polynomial": ("Axes.plot",),
    "plot.trapezoid_rule": ("Polygon", "Axes.plot"),
    "plot.vector_field": ("ArrowVectorField",),
    "plot.volume_of_revolution": ("Surface",),
}

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
PLOTTING_PRESENTATION: dict[str, dict] = {
    "plot.area_between_curves": {"parameters": {
        "x_min": {"label": "Left bound", "help": "x-value where the shaded region starts.", "unit": "axis units"},
        "x_max": {"label": "Right bound", "help": "x-value where the shaded region ends.", "unit": "axis units"}}},
    "plot.asymptote": {"summary": ["orientation", "value"], "parameters": {
        "value": {"label": "Position", "help": "x-value of a vertical asymptote, or y-value of a horizontal one.", "unit": "axis units", "group": "Math"},
        "extent": {"label": "Half length", "help": "How far the line reaches each side of the other axis, in that axis's units.", "unit": "axis units"}}},
    "plot.bar_plot": {"parameters": {
        "values": {"label": "Bar heights", "help": "Height of each bar, in the y-axis units.", "unit": "axis units"},
        "labels": {"help": "Name under each bar, in order."}}},
    "plot.complex_plane": {"parameters": {
        "x_min": {"label": "Real minimum", "help": "Smallest real part shown."},
        "x_max": {"label": "Real maximum", "help": "Largest real part shown."},
        "y_min": {"label": "Imaginary minimum", "help": "Smallest imaginary part shown."},
        "y_max": {"label": "Imaginary maximum", "help": "Largest imaginary part shown."}}},
    "plot.contour_lines": {"parameters": {"expression": {"help": "Function of x and y whose level sets are drawn. You can use + - * / ^, pi, e, sin, cos, tan, exp, ln, sqrt and abs."}}},
    "plot.level_curves": {"parameters": {"expression": {"help": "Function of x and y whose level sets are drawn. You can use + - * / ^, pi, e, sin, cos, tan, exp, ln, sqrt and abs."}}},
    "plot.derivative_graph": {"parameters": {
        "expression": {"help": "Function of x whose derivative is plotted. You can use + - * / ^, pi, e, sin, cos, tan, exp, ln, sqrt and abs."},
        "delta": {"help": "Step used to estimate the derivative; smaller is more accurate."}}},
    "plot.derivative_tangent_pair": {"parameters": {"delta": {"help": "Step used to estimate the derivative; smaller is more accurate."}}},
    "plot.tangent_at_x": {"parameters": {"at_x": {"help": "x-value of the point of tangency, in the graph's units."}}},
    "plot.discontinuity_marker": {"parameters": {"x": {"help": "x-value where the jump happens.", "unit": "axis units", "group": "Math"}}},
    "plot.discrete_plot": {"parameters": {"expression": {"label": "Sequence", "help": "Value of the sequence as a function of the index, written as x."}}},
    "plot.implicit_curve": {"parameters": {"expression": {"help": "The curve is drawn where this function of x and y equals zero."}}},
    "plot.limit_marker": {"parameters": {
        "x": {"help": "x-value being approached.", "unit": "axis units", "group": "Math"},
        "y": {"help": "Limiting y-value, where the marker is drawn.", "unit": "axis units", "group": "Math"}}},
    "plot.number_line": {"parameters": {"length": {"help": "Length of the line on screen."}}},
    "plot.number_line_point": {"parameters": {
        "value": {"help": "Number on the line where the point sits.", "group": "Math"},
        "label": {"help": "Text above the point."}}},
    "plot.parametric_implicit": {"parameters": {
        "expression": {"help": "Function of x and y. Cells where it is below the threshold are shaded."},
        "columns": {"help": "Number of grid cells across the x range."},
        "rows": {"help": "Number of grid cells across the y range."}}},
    "plot.secant_slope_group": {"parameters": {
        "at_x": {"help": "x-value of the secant's first point."},
        "delta": {"label": "Run", "help": "Horizontal distance between the secant's two points."}}},
    "plot.slope_field": {"parameters": {"expression": {"label": "dy/dx", "help": "Slope at each point as a function of x and y."}}},
    "plot.vector_field": {"parameters": {
        "columns": {"help": "Not used yet: arrows are drawn at every whole-number grid point."},
        "rows": {"help": "Not used yet: arrows are drawn at every whole-number grid point."}}},
}
