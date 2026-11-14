from __future__ import annotations

from typing import Any

from .builders import COLOR, _node, _p, _port

AXES_INPUT = [_port("axes", "2D Axes or Number Plane", "mobject", required=True,
                    requires_capabilities=["coordinate_system", "two_dimensional_axes"])]
NUMBER_LINE_INPUT = [_port("number_line", "Number Line", "mobject", required=True,
                           requires_capabilities=["number_line"])]


def _samples(default: list[float], *, min_items: int = 1, min_value: float = -20) -> dict[str, Any]:
    return _p("number_list", default, min_items=min_items, max_items=128,
              min_value=min_value, max_value=20)


def _stat(name: str, label: str, description: str, parameters: dict[str, Any],
          tags: list[str], subcategory: str, inputs: list[dict[str, Any]] = AXES_INPUT) -> dict[str, Any]:
    return _node(f"statistics.{name}", label, "Statistics & Data", description, f"statistics_{name}",
                 parameters, inputs=inputs, tags=tags, subcategory=subcategory)


_PAIRS = _p("matrix", [[-3, -1], [-1, 0.5], [0, 0.2], [1, 1.5], [3, 2]],
            min_rows=2, max_rows=64, min_cols=2, max_cols=2, min_value=-20, max_value=20)
_FIT = {"points": _PAIRS, "color": COLOR}
_DISTRIBUTION = {"samples": _samples([-2.4, -1.5, -1.5, -0.5, 0.5, 0.5, 0.5, 2.5]), "color": COLOR}
_BINS = {"samples": _samples([0.2, 0.7, 1, 1.6, 2.3, 2.8, 3.9]),
         "minimum": _p("number", 0, min=-20, max=20), "maximum": _p("number", 4, min=-20, max=20),
         "bins": _p("integer", 4, min=1, max=32), "color": COLOR}
_NORMAL = {"mean": _p("number", 0, min=-10, max=10),
           "sigma": _p("number", 1, min=0.15, max=4), "color": COLOR}
_LABELS = _p("text_list", ["A", "B", "C"], min_items=1, max_items=8, max_length=14)
_VALUES = _p("number_list", [1, 3, 2], min_items=1, max_items=8, min_value=0, max_value=20)
_COLORS = _p("color_list", ["#58a6ff", "#f1c27d", "#91d4bd", "#c69df5"],
             min_items=2, max_items=8)


STATISTICS_COMPONENTS = [
    _stat("histogram", "Histogram",
          "Bin numeric samples into equal-width intervals on connected axes. Each bar shows a count.",
          _BINS,
          ["histogram", "frequency", "bin counts", "distribution"], "Distributions"),
    _stat("scatter_plot", "Scatter Plot", "Place one dot at each pair of measured values on connected axes.",
          {**_FIT, "radius": _p("number", 0.08, min=0.02, max=0.3)},
          ["scatter", "scattered points", "observations", "paired measurements", "data points"], "Paired Data"),
    _stat("line_plot", "Measured Line Plot", "Connect measured coordinate pairs in their supplied order to show a series.",
          {**_FIT, "show_points": _p("boolean", True)},
          ["line chart", "time series", "measurements", "trend"], "Paired Data"),
    _stat("regression_line", "Least Squares Regression Line",
          "Fit a least squares line to measured pairs and draw it over the observed x range.",
          _FIT, ["regression", "least squares", "best fit", "trend line"], "Paired Data"),
    _stat("residual_plot", "Residual Plot", "Plot each observed y minus its least squares prediction against x.",
          _FIT, ["regression", "residuals", "model error", "fit diagnostics"], "Paired Data"),
    _stat("correlation", "Pearson Correlation Label", "Calculate Pearson's r from paired measurements and display it.",
          {**_FIT, "decimals": _p("integer", 3, min=0, max=6)},
          ["correlation", "pearson", "association", "paired measurements"], "Paired Data", []),
    _stat("error_bars", "Measurement Error Bars", "Draw symmetric vertical uncertainty intervals with end caps for paired measurements.",
          {**_FIT, "errors": _samples([0.2, 0.3, 0.25, 0.35, 0.3], min_items=2, min_value=0),
           "cap_width": _p("number", 0.2, min=0.04, max=1)},
          ["uncertainty", "measurement error", "confidence interval", "error bars"], "Paired Data"),
    _stat("stem_plot", "Stem Plot", "Show each measured pair with a vertical stem from y = 0 to its observed value.",
          _FIT, ["stem plot", "lollipop chart", "discrete measurements"], "Paired Data"),
    _stat("ecdf", "Empirical Cumulative Distribution", "Draw the step function for the fraction of observations at or below x.",
          _DISTRIBUTION, ["empirical cdf", "ecdf", "step function", "percentile"], "Distributions"),
    _stat("cumulative_frequency", "Grouped Cumulative Frequency",
          "Bin samples and connect running totals at each upper bin boundary, starting at zero.",
          _BINS, ["ogive", "cumulative frequency", "grouped data", "running total"], "Distributions"),
    _stat("dot_plot", "Stacked Dot Plot", "Stack one dot per observation above each observed x value.",
          {**_DISTRIBUTION, "spacing": _p("number", 0.24, min=0.08, max=1)},
          ["dot plot", "repeated samples", "frequency", "stacked observations"], "Distributions"),
    _stat("frequency_table", "Frequency Table", "Count repeated observations and display sorted values and their frequencies.",
          _DISTRIBUTION, ["frequency table", "counts", "sample summary"], "Distributions", []),
    _stat("normal_curve", "Normal Density Curve", "Plot the normalized Gaussian density for a specified mean and standard deviation.",
          _NORMAL, ["normal distribution", "gaussian", "bell curve", "density"], "Distributions"),
    _stat("std_band", "Normal Probability Band",
          "Shade the area under a normal density within a specified number of standard deviations of its mean.",
          {**_NORMAL, "deviations": _p("number", 1, min=0.1, max=4)},
          ["standard deviation", "normal probability", "68 95 99.7 rule", "sigma band"], "Distributions"),
    _stat("bar_chart", "Categorical Bar Chart", "Compare one measured value per named category with an independent chart.",
          {"labels": _LABELS, "values": _VALUES, "colors": _COLORS},
          ["categorical bar chart", "categories", "compare totals"], "Categorical Charts", []),
    _stat("stacked_bar", "Stacked Bar Chart", "Stack component totals by category using one color for each series.",
          {"labels": _LABELS, "series": _p("matrix", [[0.5, 1, 0.7], [0.4, 1.1, 0.8]],
                                          min_rows=2, max_rows=6, min_cols=1, max_cols=8, min_value=0, max_value=20),
           "colors": _COLORS},
          ["stacked bar", "composition", "series", "part to whole"], "Categorical Charts"),
    _stat("pie_chart", "Pie Chart with Legend", "Partition a circle into proportional slices and label the percentages in a legend.",
          {"labels": _LABELS, "values": _VALUES, "colors": _COLORS},
          ["pie chart", "proportion", "percentage", "part to whole"], "Categorical Charts", []),
    _stat("center_marker", "Center of a Sample", "Mark the mean, median, or all tied modes on a connected number line.",
          {**_DISTRIBUTION, "measure": _p("enum", "mean", options=["mean", "median", "mode"])},
          ["mean marker", "median marker", "mode marker", "central tendency"], "Summary Markers", NUMBER_LINE_INPUT),
    _stat("quartile_markers", "Quartile Markers", "Mark the 25th, 50th, and 75th percentiles using linear interpolation. Use these marks to explain the middle half of a box and whisker plot.",
          _DISTRIBUTION, ["quartiles", "percentiles", "q1 q2 q3", "median", "box and whisker", "outliers"], "Summary Markers", NUMBER_LINE_INPUT),
    _stat("iqr_bracket", "Interquartile Range Bracket", "Span Q1 to Q3 with a labeled brace and show their numerical difference.",
          _DISTRIBUTION, ["interquartile range", "iqr", "middle half", "spread"], "Summary Markers", NUMBER_LINE_INPUT),
    _stat("box_plot", "Tukey Box Plot", "Draw the quartile box, median, whiskers to observations within 1.5 IQR, and outliers.",
          _DISTRIBUTION, ["box plot", "box whisker", "tukey", "outliers", "spread"], "Summary Markers", NUMBER_LINE_INPUT),
]

STATISTICS_MANIM_SYMBOLS = {
    "statistics.histogram": ("Axes.c2p", "Polygon", "VGroup"),
    "statistics.scatter_plot": ("Axes.c2p", "Dot", "VGroup"),
    "statistics.line_plot": ("Axes.plot_line_graph",),
    "statistics.regression_line": ("Axes.c2p", "Line"),
    "statistics.residual_plot": ("Axes.c2p", "Dot", "VGroup"),
    "statistics.correlation": ("Text",),
    "statistics.error_bars": ("Axes.c2p", "Line", "VGroup"),
    "statistics.stem_plot": ("Axes.c2p", "Line", "Dot"),
    "statistics.ecdf": ("Axes.c2p", "Line", "VGroup"),
    "statistics.cumulative_frequency": ("Axes.plot_line_graph",),
    "statistics.dot_plot": ("Axes.c2p", "Dot", "VGroup"),
    "statistics.frequency_table": ("Table", "Text"),
    "statistics.normal_curve": ("Axes.plot",),
    "statistics.std_band": ("Axes.c2p", "Polygon"),
    "statistics.bar_chart": ("BarChart", "Text"),
    "statistics.stacked_bar": ("Axes.c2p", "Polygon", "Text"),
    "statistics.pie_chart": ("Sector", "Text", "VGroup"),
    "statistics.center_marker": ("NumberLine.number_to_point", "Dot", "Text"),
    "statistics.quartile_markers": ("NumberLine.number_to_point", "Dot", "Text"),
    "statistics.iqr_bracket": ("NumberLine.number_to_point", "BraceBetweenPoints", "Text"),
    "statistics.box_plot": ("NumberLine.number_to_point", "Polygon", "Line", "Dot"),
}


def statistics_parameter_error(kind: str, values: dict[str, Any]) -> str | None:
    if kind in {"statistics_histogram", "statistics_cumulative_frequency"}:
        lower, upper = values["minimum"], values["maximum"]
        if lower >= upper:
            return "Bin minimum must be smaller than maximum."
        if any(not lower <= sample <= upper for sample in values["samples"]):
            return "Every sample must be inside the specified bin range."
    if kind in {"statistics_regression_line", "statistics_residual_plot", "statistics_correlation"}:
        if len({point[0] for point in values["points"]}) < 2:
            return "At least two distinct x values are required."
        if kind == "statistics_correlation" and len({point[1] for point in values["points"]}) < 2:
            return "Pearson correlation requires at least two distinct y values."
    if kind == "statistics_error_bars" and len(values["points"]) != len(values["errors"]):
        return "Provide one uncertainty value for each measured point."
    if kind in {"statistics_bar_chart", "statistics_pie_chart"}:
        if len(values["labels"]) != len(values["values"]):
            return "Provide one category label for each value."
        if kind == "statistics_pie_chart" and not any(values["values"]):
            return "A pie chart needs at least one positive value."
    if kind == "statistics_stacked_bar" and len(values["labels"]) != len(values["series"][0]):
        return "Provide one label for each column of the series matrix."
    if kind == "statistics_frequency_table" and len(set(values["samples"])) > 20:
        return "A frequency table supports at most 20 distinct values."
    return None

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
STATISTICS_PRESENTATION: dict[str, dict] = {
    "statistics.histogram": {"summary": ["samples", "bins"], "parameters": {
        "minimum": {"help": "Lower edge of the first bin.", "unit": "axis units"},
        "maximum": {"help": "Upper edge of the last bin.", "unit": "axis units"}}},
    "statistics.cumulative_frequency": {"summary": ["samples", "bins"], "parameters": {
        "minimum": {"help": "Lower edge of the first bin.", "unit": "axis units"},
        "maximum": {"help": "Upper edge of the last bin.", "unit": "axis units"}}},
    "statistics.scatter_plot": {"parameters": {"radius": {"label": "Dot size", "help": "Radius of each dot."}}},
    "statistics.bar_chart": {"parameters": {
        "labels": {"help": "Name of each category, in order."},
        "values": {"help": "Height of each category's bar, in the same order as the labels."}}},
    "statistics.stacked_bar": {"parameters": {"labels": {"help": "Name of each category (one per column of Series)."}}},
    "statistics.pie_chart": {"parameters": {
        "labels": {"help": "Name of each slice, in order."},
        "values": {"help": "Size of each slice; slices are drawn in proportion to these."}}},
}
