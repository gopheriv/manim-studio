from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from itertools import accumulate
from math import ceil, pi, tau
from statistics import correlation, fmean, linear_regression, median
from typing import Any

from .compiler import ObjectEmitter, _color, _input_id, _num, _var


def _axes(inputs: dict[str, str | list[str]]) -> str:
    return _var(_input_id(inputs, "axes"))


def _point(axes: str, x: float, y: float) -> str:
    return f"{axes}.c2p({_num(x)}, {_num(y)})"


def _bar(axes: str, left: float, right: float, low: float, high: float, color: str) -> str:
    corners = ", ".join(_point(axes, x, y) for x, y in [(left, low), (right, low), (right, high), (left, high)])
    return f"Polygon({corners}, color={color}, fill_opacity=0.78, stroke_width=1.5)"


def _group(items: list[str]) -> str:
    return f"VGroup({', '.join(items)})"


def _dots(axes: str, points: list[tuple[float, float]], color: str, radius: float = 0.08) -> str:
    return _group([f"Dot({_point(axes, x, y)}, radius={_num(radius)}, color={color})" for x, y in points])


def _line(axes: str, start: tuple[float, float], end: tuple[float, float], color: str) -> str:
    return f"Line({_point(axes, *start)}, {_point(axes, *end)}, color={color})"


def _text(label: str, color: str, size: int = 28) -> str:
    return f"Text({label!r}, font_size={size}, color={color})"


def _bin_counts(p: dict[str, Any]) -> tuple[list[float], list[int]]:
    low, high, bins = p["minimum"], p["maximum"], int(p["bins"])
    edges = [low + (high - low) * index / bins for index in range(bins)] + [high]
    counts = [0] * bins
    for value in p["samples"]:
        counts[min(bins - 1, bisect_right(edges, value) - 1)] += 1
    return edges, counts


def _histogram(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, color = _axes(inputs), _color(p["color"])
    edges, counts = _bin_counts(p)
    return _group([_bar(axes, edges[index], edges[index + 1], 0, count, color)
                   for index, count in enumerate(counts) if count])


def _fit_plot(p: dict[str, Any], inputs: dict[str, str | list[str]], *, residual: bool) -> str:
    xs, ys = zip(*p["points"], strict=True)
    slope, intercept = linear_regression(xs, ys)
    axes, color = _axes(inputs), _color(p["color"])
    if residual:
        return _dots(axes, [(x, y - (slope * x + intercept)) for x, y in zip(xs, ys, strict=True)], color)
    low, high = min(xs), max(xs)
    return _line(axes, (low, slope * low + intercept), (high, slope * high + intercept), color)


def _line_plot(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    xs, ys = zip(*p["points"], strict=True)
    return (f"{_axes(inputs)}.plot_line_graph({list(xs)!r}, {list(ys)!r}, "
            f"line_color={_color(p['color'])}, add_vertex_dots={p['show_points']!r})")


def _correlation(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    xs, ys = zip(*p["points"], strict=True)
    return _text(f"Pearson r = {correlation(xs, ys):.{int(p['decimals'])}f}", _color(p["color"]), 40)


def _error_bars(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, color = _axes(inputs), _color(p["color"])
    half = p["cap_width"] / 2
    lines = []
    for (x, y), error in zip(p["points"], p["errors"], strict=True):
        if error:
            lines.append(_line(axes, (x, y - error), (x, y + error), color))
        for edge in [y - error, y + error] if error else [y]:
            lines.append(_line(axes, (x - half, edge), (x + half, edge), color))
    return _group(lines)


def _stem_plot(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, color = _axes(inputs), _color(p["color"])
    return _group([*[_line(axes, (x, 0), (x, y), color) for x, y in p["points"] if y],
                   _dots(axes, p["points"], color)])


def _ecdf(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, color = _axes(inputs), _color(p["color"])
    n = len(p["samples"])
    count, previous_x = 0, None
    lines = []
    for x, multiplicity in sorted(Counter(p["samples"]).items()):
        if previous_x is not None:
            lines.append(_line(axes, (previous_x, count / n), (x, count / n), color))
        lines.append(_line(axes, (x, count / n), (x, (count + multiplicity) / n), color))
        count += multiplicity
        previous_x = x
    return _group(lines)


def _ogive(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    edges, counts = _bin_counts(p)
    cumulative = [0, *accumulate(counts)]
    return (f"{_axes(inputs)}.plot_line_graph({edges!r}, {cumulative!r}, "
            f"line_color={_color(p['color'])}, vertex_dot_radius=0.06)")


def _dot_plot(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    step = p["spacing"]
    points = [(x, step * (index + 0.5)) for x, count in sorted(Counter(p["samples"]).items())
              for index in range(count)]
    return _dots(_axes(inputs), points, _color(p["color"]), min(0.08, step * 0.25))


def _frequency_table(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    color = _color(p["color"])
    rows = [[_display(value), str(count)] for value, count in sorted(Counter(p["samples"]).items())]
    labels = ", ".join(_text(label, color) for label in ("Value", "Frequency"))
    cell = f"lambda _cell: Text(_cell, font_size=24, color={color})"
    table = (f"Table({rows!r}, col_labels=[{labels}], element_to_mobject={cell}, "
             "h_buff=0.65, v_buff=0.20, include_outer_lines=True)")
    return f"(lambda _table: _table.scale(min(1, 5.5 / _table.height)))({table})"


def _density(p: dict[str, Any]) -> str:
    mean, sigma = _num(p["mean"]), _num(p["sigma"])
    return f"np.exp(-0.5 * ((x - {mean}) / {sigma}) ** 2) / ({sigma} * np.sqrt({2 * pi!r}))"


def _normal_curve(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    low, high = (p["mean"] + sign * 4 * p["sigma"] for sign in (-1, 1))
    return (f"{_axes(inputs)}.plot(lambda x: {_density(p)}, x_range=[{_num(low)}, {_num(high)}, "
            f"{_num(p['sigma'] / 12)}], color={_color(p['color'])})")


def _std_band(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, color = _axes(inputs), _color(p["color"])
    width = p["deviations"] * p["sigma"]
    low, high = p["mean"] - width, p["mean"] + width
    density = _density(p)
    return (f"Polygon({_point(axes, low, 0)}, "
            f"*[{axes}.c2p(x, {density}) for x in np.linspace({_num(low)}, {_num(high)}, 65)], "
            f"{_point(axes, high, 0)}, color={color}, fill_opacity=0.45, stroke_width=1.5)")


def _bar_chart(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    step = max(1, ceil(max(p["values"]) / 4))
    return (f"BarChart({p['values']!r}, bar_names={p['labels']!r}, bar_colors={p['colors']!r}, "
            f"y_range=[0, {step * 4}, {step}], x_length=9, y_length=4, "
            "x_axis_config={'label_constructor': Text}, y_axis_config={'label_constructor': Text})")


def _stacked_bars(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    axes, colors = _axes(inputs), p["colors"]
    bars = []
    for index, (name, values) in enumerate(zip(p["labels"], zip(*p["series"], strict=True), strict=True)):
        bottom = 0.0
        center = index - (len(p["labels"]) - 1) / 2
        for series, value in enumerate(values):
            if value:
                bars.append(_bar(axes, center - 0.34, center + 0.34, bottom, bottom + value,
                                 _color(colors[series % len(colors)])))
            bottom += value
        bars.append(f"{_text(name, 'WHITE', 20)}.next_to({_point(axes, center, 0)}, DOWN, buff=0.18)")
    return _group(bars)


def _pie_chart(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    start = 0.0
    total = sum(p["values"])
    sectors, legend = [], []
    for index, (label, value) in enumerate(zip(p["labels"], p["values"], strict=True)):
        fraction = value / total
        sweep = tau * fraction
        color = _color(p["colors"][index % len(p["colors"])])
        if value:
            sectors.append(f"Sector(radius=1.8, start_angle={_num(start)}, angle={_num(sweep)}, "
                           f"color={color}, fill_opacity=0.86, stroke_width=0.6)")
        legend.append(_text(f"{label}: {fraction:.1%}", color, 25))
        start += sweep
    return (f"VGroup({_group(sectors)}, {_group(legend)}.arrange(DOWN, aligned_edge=LEFT, buff=0.17))"
            ".arrange(RIGHT, buff=0.6)")


def _display(value: float) -> str:
    return f"{value:.12g}"


def _line_point(inputs: dict[str, str | list[str]], value: float, height: float = 0) -> str:
    axis = _var(_input_id(inputs, "number_line"))
    return f"({axis}.number_to_point({_num(value)}) + {_num(height)} * UP)"


def _quantile(samples: list[float], fraction: float) -> float:
    ordered = sorted(samples)
    index = fraction * (len(ordered) - 1)
    low, high = int(index), ceil(index)
    return ordered[low] + (ordered[high] - ordered[low]) * (index - low)


def _number_line_markers(values: list[tuple[str, float]], color: str,
                         inputs: dict[str, str | list[str]]) -> str:
    items = []
    for index, (label, value) in enumerate(values):
        point = _line_point(inputs, value)
        items.extend([f"Dot({point}, radius=0.075, color={color})",
                      f"{_text(label, color, 22)}.next_to({point}, UP, buff={0.18 + (index % 3) * 0.28!r})"])
    return _group(items)


def _center_marker(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    samples, measure, color = p["samples"], p["measure"], _color(p["color"])
    if measure == "mode":
        counts = Counter(samples)
        maximum = max(counts.values())
        if maximum == 1:
            return f"{_text('No repeated mode', color)}.next_to({_line_point(inputs, median(samples))}, UP)"
        values = sorted(value for value, count in counts.items() if count == maximum)
    else:
        values = [fmean(samples) if measure == "mean" else median(samples)]
    return _number_line_markers([(f"{measure.title()} {_display(value)}", value) for value in values], color, inputs)


def _quartile_markers(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    quartiles = [_quantile(p["samples"], f) for f in (0.25, 0.5, 0.75)]
    return _number_line_markers([(f"Q{i} {_display(value)}", value)
                                 for i, value in enumerate(quartiles, start=1)], _color(p["color"]), inputs)


def _iqr(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    low, high = (_quantile(p["samples"], f) for f in (0.25, 0.75))
    color = _color(p["color"])
    label = _text(f"IQR = {_display(high - low)}", color)
    if low == high:
        return f"{label}.next_to({_line_point(inputs, low)}, DOWN)"
    return (f"(lambda _brace: VGroup(_brace, {label}.next_to(_brace, DOWN)))("
            f"BraceBetweenPoints({_line_point(inputs, low)}, {_line_point(inputs, high)}, direction=DOWN, color={color}))")


def _box_plot(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    q1, q2, q3 = (_quantile(p["samples"], f) for f in (0.25, 0.5, 0.75))
    reach = 1.5 * (q3 - q1)
    inside = [value for value in p["samples"] if q1 - reach <= value <= q3 + reach]
    low, high = min(inside), max(inside)
    color = _color(p["color"])

    def point(value: float, height: float = 0.45) -> str:
        return _line_point(inputs, value, height)

    items = []
    if q1 != q3:
        corners = ", ".join(point(x, y) for x, y in [(q1, 0.15), (q3, 0.15), (q3, 0.75), (q1, 0.75)])
        items.append(f"Polygon({corners}, color={color}, fill_opacity=0.30)")
    items.append(f"Line({point(q2, 0.15)}, {point(q2, 0.75)}, color={color})")
    for whisker, quartile in [(low, q1), (high, q3)]:
        if whisker != quartile:
            items.extend([f"Line({point(whisker)}, {point(quartile)}, color={color})",
                          f"Line({point(whisker, 0.27)}, {point(whisker, 0.63)}, color={color})"])
    items.extend(f"Dot({point(value)}, radius=0.065, color={color})"
                 for value in sorted(set(p["samples"]) - set(inside)))
    return _group(items)


STATISTICS_OBJECT_EMITTERS: dict[str, ObjectEmitter] = {
    "statistics_histogram": _histogram,
    "statistics_scatter_plot": lambda p, i: _dots(_axes(i), p["points"], _color(p["color"]), p["radius"]),
    "statistics_line_plot": _line_plot,
    "statistics_regression_line": lambda p, i: _fit_plot(p, i, residual=False),
    "statistics_residual_plot": lambda p, i: _fit_plot(p, i, residual=True),
    "statistics_correlation": _correlation,
    "statistics_error_bars": _error_bars,
    "statistics_stem_plot": _stem_plot,
    "statistics_ecdf": _ecdf,
    "statistics_cumulative_frequency": _ogive,
    "statistics_dot_plot": _dot_plot,
    "statistics_frequency_table": _frequency_table,
    "statistics_normal_curve": _normal_curve,
    "statistics_std_band": _std_band,
    "statistics_bar_chart": _bar_chart,
    "statistics_stacked_bar": _stacked_bars,
    "statistics_pie_chart": _pie_chart,
    "statistics_center_marker": _center_marker,
    "statistics_quartile_markers": _quartile_markers,
    "statistics_iqr_bracket": _iqr,
    "statistics_box_plot": _box_plot,
}
