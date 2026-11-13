from __future__ import annotations

import ast
import copy
import math
from typing import Any

from .emit import ObjectEmitter, _color, _input_id, _num, _var


def _expression(source: str, *, from_name: str | None = None, to_name: str | None = None) -> str:
    tree = ast.parse(source, mode="eval")

    class Convert(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.AST:
            if from_name and node.id == from_name:
                replacement = ast.parse(to_name or node.id, mode="eval").body
                return ast.copy_location(copy.deepcopy(replacement), node)
            if node.id in {"sin", "cos", "tan", "exp", "log", "sqrt", "abs"}:
                return ast.copy_location(ast.Attribute(value=ast.Name(id="np", ctx=ast.Load()), attr=node.id, ctx=node.ctx), node)
            return node

    return ast.unparse(ast.fix_missing_locations(Convert().visit(tree)))


TANGENT_PREAMBLE = r'''
def _tangent_at_x(axes, graph, x0, half_width, color):
    function = graph.underlying_function
    y0 = function(x0)
    slope = (function(x0 + 1e-6) - function(x0 - 1e-6)) / 2e-6
    line = Line(axes.c2p(x0 - half_width, y0 - slope * half_width),
                axes.c2p(x0 + half_width, y0 + slope * half_width), color=color)
    anchor = [graph.get_start().copy()]

    # Until the tangent is introduced it follows its graph, so moving the axes and graph first still
    # draws it on the curve. Once it is in the scene it is an ordinary object again.
    def follow_graph(moved):
        line.shift(moved.get_start() - anchor[0])
        anchor[0] = moved.get_start().copy()

    def stop_following(_line):
        graph.remove_updater(follow_graph)
        line.remove_updater(stop_following)

    graph.add_updater(follow_graph)
    line.add_updater(stop_following)
    return line
'''


def _axes(inputs: dict[str, str | list[str]], key: str = "axes") -> str:
    return _var(_input_id(inputs, key))


def _curve(axes: str, expression: str, p: dict[str, Any], color: str | None = None) -> str:
    return (f"{axes}.plot(lambda x: {_expression(expression)}, "
            f"x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], "
            f"color={color or _color(p['color'])})")


def _plot_emitters() -> dict[str, ObjectEmitter]:
    def area_between(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes = _axes(i)
        upper = _curve(axes, p["upper"], p)
        lower = _curve(axes, p["lower"], p)
        area = (f"{axes}.get_area(_upper, x_range=({_num(p['x_min'])}, {_num(p['x_max'])}), "
                f"bounded_graph=_lower, color={_color(p['color'])}, opacity={_num(p['fill_opacity'])})")
        return f"(lambda _upper, _lower: VGroup(_upper, _lower, {area}))({upper}, {lower})"

    def asymptote(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes = _axes(i)
        value, extent, color = _num(p["value"]), _num(p["extent"]), _color(p["color"])
        if p["orientation"] == "vertical":
            start, end = f"{axes}.c2p({value}, -{extent})", f"{axes}.c2p({value}, {extent})"
        else:
            start, end = f"{axes}.c2p(-{extent}, {value})", f"{axes}.c2p({extent}, {value})"
        return f"DashedLine({start}, {end}, color={color}, dash_length=0.12)"

    def bar_plot(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, color = _axes(i), _color(p["color"])
        values, labels = repr(p["values"]), repr(p["labels"])
        corners = ", ".join(f"{axes}.c2p({x}, {y})" for x, y in (
            ("index - 0.275", "0"), ("index + 0.275", "0"),
            ("index + 0.275", "value"), ("index - 0.275", "value"),
        ))
        return (f"VGroup(*[VGroup(Polygon({corners}, color={color}, fill_opacity=0.55), "
                f"Text(label, font_size=20).next_to({axes}.c2p(index, 0), DOWN, buff=0.12))"
                f" for index, (value, label) in enumerate(zip({values}, {labels}))])")

    def complex_plane(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        color = _color(p["color"])
        return (f"ComplexPlane(x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}, 1], "
                f"y_range=[{_num(p['y_min'])}, {_num(p['y_max'])}, 1], "
                f"axis_config={{'color': {color}}}, background_line_style={{'stroke_color': {color}, 'stroke_opacity': 0.4}})")

    def contours(p: dict[str, Any], i: dict[str, str | list[str]], *, labeled: bool) -> str:
        axes, expression, color = _axes(i), _expression(p["expression"]), _color(p["color"])
        levels = repr(p["levels"])
        contours = (f"[ImplicitFunction(lambda x, y, level=level: ({expression}) - level, "
                    f"x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], y_range=[{_num(p['y_min'])}, {_num(p['y_max'])}], "
                    f"max_quads=360, color={color}) for level in {levels}]")
        if not labeled:
            return f"VGroup(*{contours})"
        labels = (f"[Text(f'c={{level:g}}', font_size=18, color={color}).move_to("
                  f"{axes}.c2p({ _num(p['x_min']) } + 0.2 * ({_num(p['x_max'])} - {_num(p['x_min'])}), level)) "
                  f"for level in {levels}]")
        return f"VGroup(*{contours}, *{labels})"

    def derivative_graph(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, f, delta = _axes(i), _expression(p["expression"]), _num(p["delta"])
        derivative = f"{axes}.plot(lambda x: (_f(x + {delta}) - _f(x - {delta})) / (2 * {delta}), x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], color={_color(p['color'])})"
        return f"(lambda _f: {derivative})(lambda x: {f})"

    def derivative_tangent_pair(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, f, delta = _axes(i), _expression(p["expression"]), _num(p["delta"])
        graph = f"{axes}.plot(lambda x: {f}, x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], color={_color(p['color'])})"
        derivative = f"{axes}.plot(lambda x: (_f(x + {delta}) - _f(x - {delta})) / (2 * {delta}), x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], color=YELLOW)"
        alpha = (float(p["at_x"]) - float(p["x_min"])) / (float(p["x_max"]) - float(p["x_min"]))
        tangent = f"TangentLine(_graph, {_num(alpha)}, length=2.5, color=RED)"
        return f"(lambda _f: (lambda _graph: VGroup(_graph, {derivative}, {tangent}))({graph}))(lambda x: {f})"

    def tangent_at_x(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        return (f"_tangent_at_x({_axes(i)}, {_var(_input_id(i, 'graph'))}, {_num(p['at_x'])}, "
                f"{_num(p['half_width'])}, {_color(p['color'])})")

    def differential_solution(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes = _axes(i)
        f = (f"{_num(p['initial_value'])} * np.exp({_num(p['rate'])} * "
             f"(x - {_num(p['initial_x'])}))")
        return f"{axes}.plot(lambda x: {f}, x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], color={_color(p['color'])})"

    def discontinuity(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, x, color = _axes(i), _num(p["x"]), _color(p["color"])
        left, right = _num(p["left_value"]), _num(p["right_value"])
        return (f"VGroup(Dot({axes}.c2p({x}, {left}), color={color}), "
                f"Circle(radius=0.09, color={color}, fill_opacity=0).move_to({axes}.c2p({x}, {right})), "
                f"DashedLine({axes}.c2p({x}, {left}), {axes}.c2p({x}, {right}), color={color}, dash_length=0.08))")

    def discrete_plot(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, f, color = _axes(i), _expression(p["expression"]), _color(p["color"])
        xs = f"list(range({int(p['minimum_index'])}, {int(p['maximum_index']) + 1}))"
        points = f"[{axes}.c2p(n, _f(n)) for n in {xs}]"
        return (f"(lambda _f: (lambda _points: VGroup(*[Dot(point, color={color}) for point in _points], "
                f"*[Line(_points[i], _points[i + 1], color={color}) for i in range(len(_points) - 1)]))({points}))(lambda x: {f})")

    def fourier(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, terms = _axes(i), int(p["terms"])
        series = f"(4 / PI) * sum(np.sin(n * x) / n for n in range(1, {2 * terms}, 2))"
        return f"{axes}.plot(lambda x: {series}, x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], color={_color(p['color'])})"

    def implicit_curve(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        # TODO(axes): ImplicitFunction ignores the connected axes; Axes.plot_implicit_curve would align it.
        _axes(i)
        expr = _expression(p["expression"])
        return (f"ImplicitFunction(lambda x, y: {expr}, x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], "
                f"y_range=[{_num(p['y_min'])}, {_num(p['y_max'])}], max_quads=700, color={_color(p['color'])})")

    def integral_area(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes = _axes(i)
        graph = _curve(axes, p["expression"], {**p, "x_min": p["left"], "x_max": p["right"]})
        area = (f"{axes}.get_area(_graph, x_range=({_num(p['left'])}, {_num(p['right'])}), "
                f"color={_color(p['color'])}, opacity={_num(p['fill_opacity'])})")
        return f"(lambda _graph: VGroup(_graph, {area}))({graph})"

    def interval(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes = _axes(i)
        corners = [f"{axes}.c2p({_num(p[x])}, {_num(p[y])})" for x, y in (("left", "bottom"), ("right", "bottom"), ("right", "top"), ("left", "top"))]
        return f"Polygon({', '.join(corners)}, color={_color(p['color'])}, fill_opacity={_num(p['fill_opacity'])}, stroke_width=0)"

    def limit_marker(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, point, color = _axes(i), f"{_axes(i)}.c2p({_num(p['x'])}, {_num(p['y'])})", _color(p["color"])
        marker = f"Circle(radius=0.09, color={color}, fill_opacity=0).move_to({point})" if p["open_circle"] else f"Dot({point}, color={color})"
        return f"VGroup(DashedLine({axes}.c2p({_num(p['x'])}, 0), {point}, color={color}), {marker})"

    def number_line(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        return (f"NumberLine(x_range=[{_num(p['minimum'])}, {_num(p['maximum'])}, 1], "
                f"length={_num(p['length'])}, include_numbers=True, color={_color(p['color'])})")

    def number_line_point(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        line = _axes(i, "line")
        point = f"{line}.number_to_point({_num(p['value'])})"
        return (f"VGroup(Dot({point}, color={_color(p['color'])}), "
                f"Text({p['label']!r}, color={_color(p['color'])}).next_to({point}, UP, buff=0.12))")

    def parametric_curve(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes = _axes(i)
        x = _expression(p["x_expression"], from_name="x", to_name="t")
        y = _expression(p["y_expression"], from_name="x", to_name="t")
        return (f"ParametricFunction(lambda t: {axes}.c2p({x}, {y}), "
                f"t_range=({_num(p['t_min'])}, {_num(p['t_max'])}), color={_color(p['color'])})")

    def implicit_region(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, expression = _axes(i), _expression(p["expression"])
        columns, rows = int(p["columns"]), int(p["rows"])
        x0, x1 = _num(p["x_min"]), _num(p["x_max"])
        y0, y1 = _num(p["y_min"]), _num(p["y_max"])
        threshold, color = _num(p["threshold"]), _color(p["color"])
        return (
            f"(lambda _f: VGroup(*[Polygon({axes}.c2p({x0} + ix * ({x1} - {x0}) / {columns}, {y0} + iy * ({y1} - {y0}) / {rows}), "
            f"{axes}.c2p({x0} + (ix + 1) * ({x1} - {x0}) / {columns}, {y0} + iy * ({y1} - {y0}) / {rows}), "
            f"{axes}.c2p({x0} + (ix + 1) * ({x1} - {x0}) / {columns}, {y0} + (iy + 1) * ({y1} - {y0}) / {rows}), "
            f"{axes}.c2p({x0} + ix * ({x1} - {x0}) / {columns}, {y0} + (iy + 1) * ({y1} - {y0}) / {rows}), "
            f"color={color}, fill_opacity=0.28, stroke_width=0) "
            f"for ix in range({columns}) for iy in range({rows}) "
            f"if _f({x0} + (ix + 0.5) * ({x1} - {x0}) / {columns}, {y0} + (iy + 0.5) * ({y1} - {y0}) / {rows}) <= {threshold}]))"
            f"(lambda x, y: {expression})"
        )

    def polar_area(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        plane, expr = _axes(i, "plane"), _expression(p["radius_expression"], from_name="theta", to_name="theta")
        samples = int(p["samples"])
        points = (f"[{plane}.polar_to_point(({expr}), theta) for theta in "
                  f"np.linspace({_num(p['theta_min'])}, {_num(p['theta_max'])}, {samples})]")
        return f"Polygon(ORIGIN, *{points}, color={_color(p['color'])}, fill_opacity=0.35, stroke_width=0)"

    def polar_curve(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        plane = _axes(i, "plane")
        expr = _expression(p["radius_expression"], from_name="theta", to_name="t")
        return (f"ParametricFunction(lambda t: {plane}.polar_to_point({expr}, t), "
                f"t_range=({_num(p['theta_min'])}, {_num(p['theta_max'])}), color={_color(p['color'])})")

    def polar_plane(p: dict[str, Any], _i: dict[str, str | list[str]]) -> str:
        color = _color(p["color"])
        return (f"PolarPlane(radius_max={_num(p['radius_max'])}, radius_step={_num(p['radius_step'])}, "
                f"radius_config={{'color': {color}}}).set_color({color})")

    def riemann(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes = _axes(i)
        graph = _curve(axes, p["expression"], {**p, "x_min": p["left"], "x_max": p["right"]})
        rects = (f"{axes}.get_riemann_rectangles(_graph, x_range=[{_num(p['left'])}, {_num(p['right'])}], "
                 f"dx={_num(p['dx'])}, input_sample_type={p['sample']!r}, color={_color(p['color'])}, fill_opacity=0.6)")
        return f"(lambda _graph: VGroup(_graph, {rects}))({graph})"

    def slope_group(p: dict[str, Any], i: dict[str, str | list[str]], *, tangent: bool) -> str:
        axes = _axes(i)
        graph = _curve(axes, p["expression"], p)
        delta = _num(0.03 if tangent else p["delta"])
        group = (f"{axes}.get_secant_slope_group({_num(p['at_x'])}, _graph, dx={delta}, "
                 f"dx_line_color={_color(p['color'])}, dy_line_color={_color(p['color'])}, "
                 f"secant_line_color={_color(p['color'])}, include_secant_line=True)")
        return f"(lambda _graph: VGroup(_graph, {group}))({graph})"

    def slope_field(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, field = _axes(i), _expression(p["expression"])
        nx, ny, length = int(p["columns"]), int(p["rows"]), _num(p["segment_length"])
        xmin, xmax = _num(p["x_min"]), _num(p["x_max"])
        ymin, ymax = _num(p["y_min"]), _num(p["y_max"])
        color = _color(p["color"])
        half = f"({length} / 2)"
        denominator = "np.sqrt(1 + (_f(x, y))**2)"
        dx = f"{half} / {denominator}"
        dy = f"_f(x, y) * {half} / {denominator}"
        return (
            f"(lambda _f: VGroup(*[Line({axes}.c2p(x - ({dx}), y - ({dy})), "
            f"{axes}.c2p(x + ({dx}), y + ({dy})), color={color}) "
            f"for ix in range({nx}) for iy in range({ny}) "
            f"for x in [{xmin} + (ix + 0.5) * ({xmax} - {xmin}) / {nx}] "
            f"for y in [{ymin} + (iy + 0.5) * ({ymax} - {ymin}) / {ny}]]))(lambda x, y: {field})"
        )

    def stream_lines(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        u_at_p = _expression(_expression(p["u_expression"], from_name="x", to_name="p[0]"), from_name="y", to_name="p[1]")
        v_at_p = _expression(_expression(p["v_expression"], from_name="x", to_name="p[0]"), from_name="y", to_name="p[1]")
        return (f"StreamLines(lambda p: np.array([{u_at_p}, {v_at_p}, 0.0]), "
                f"x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}, 1], y_range=[{_num(p['y_min'])}, {_num(p['y_max'])}, 1], "
                f"dt={_num(p['dt'])}, virtual_time={_num(p['virtual_time'])}, max_anchors_per_line=60, color={_color(p['color'])})")

    def taylor(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, degree, family = _axes(i), int(p["degree"]), p["function"]
        if family == "exp":
            source = "np.exp(x)"
            terms = [f"x**{n} / {math.factorial(n)}" for n in range(degree + 1)]
        elif family == "sin":
            source = "np.sin(x)"
            terms = [f"(-1)**{k} * x**{2 * k + 1} / {math.factorial(2 * k + 1)}" for k in range((degree + 1) // 2)]
        elif family == "cos":
            source = "np.cos(x)"
            terms = [f"(-1)**{k} * x**{2 * k} / {math.factorial(2 * k)}" for k in range(degree // 2 + 1)]
        else:
            source = "1 / (1 - x)"
            terms = [f"x**{n}" for n in range(degree + 1)]
        polynomial = " + ".join(terms) or "0.0"
        true_graph = f"{axes}.plot(lambda x: {source}, x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], color={_color(p['color'])})"
        approximation = f"{axes}.plot(lambda x: {polynomial}, x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}], color=YELLOW)"
        return f"VGroup({true_graph}, {approximation})"

    def trapezoid(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, f = _axes(i), _expression(p["expression"])
        n, left, right, color = int(p["trapezoids"]), _num(p["left"]), _num(p["right"]), _color(p["color"])
        graph = f"{axes}.plot(lambda x: {f}, x_range=[{left}, {right}], color={color})"
        pieces = (f"VGroup(*[Polygon({axes}.c2p(_x0, 0), {axes}.c2p(_x0, _f(_x0)), "
                  f"{axes}.c2p(_x1, _f(_x1)), {axes}.c2p(_x1, 0), color={color}, fill_opacity=0.4) "
                  f"for i in range({n}) for _x0, _x1 in [({left} + i * ({right} - {left}) / {n}, {left} + (i + 1) * ({right} - {left}) / {n})]])")
        return f"(lambda _f: VGroup({graph}, {pieces}))(lambda x: {f})"

    def vector_field(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        u_at_p = _expression(_expression(p["u_expression"], from_name="x", to_name="p[0]"), from_name="y", to_name="p[1]")
        v_at_p = _expression(_expression(p["v_expression"], from_name="x", to_name="p[0]"), from_name="y", to_name="p[1]")
        return (f"ArrowVectorField(lambda p: np.array([{u_at_p}, {v_at_p}, 0.0]), "
                f"x_range=[{_num(p['x_min'])}, {_num(p['x_max'])}, 1], y_range=[{_num(p['y_min'])}, {_num(p['y_max'])}, 1], "
                f"length_func=lambda norm: min(0.7, 0.25 * norm), color={_color(p['color'])}, "
                f"vector_config={{'max_tip_length_to_length_ratio': 0.2}})")

    def volume_of_revolution(p: dict[str, Any], i: dict[str, str | list[str]]) -> str:
        axes, f = _axes(i), _expression(p["expression"], from_name="x", to_name="u")
        surface = (f"Surface(lambda u, v: np.array([u, ({f}) * np.cos(v), ({f}) * np.sin(v)]), "
                f"u_range=({_num(p['x_min'])}, {_num(p['x_max'])}), v_range=(0, 2 * PI), "
                f"resolution=({int(p['resolution'])}, {int(p['resolution'])}), fill_color={_color(p['color'])}, "
                f"fill_opacity={_num(p['fill_opacity'])}, stroke_color={_color(p['color'])})")
        return f"VGroup({axes}.copy(), {surface})"

    return {
        "plot_area_between_curves": area_between,
        "plot_asymptote": asymptote,
        "plot_bar_plot": bar_plot,
        "plot_complex_plane": complex_plane,
        "plot_contour_lines": lambda p, i: contours(p, i, labeled=False),
        "plot_derivative_graph": derivative_graph,
        "plot_derivative_tangent_pair": derivative_tangent_pair,
        "plot_tangent_at_x": tangent_at_x,
        "plot_differential_solution": differential_solution,
        "plot_discontinuity_marker": discontinuity,
        "plot_discrete_plot": discrete_plot,
        "plot_fourier_series": fourier,
        "plot_implicit_curve": implicit_curve,
        "plot_integral_area": integral_area,
        "plot_interval": interval,
        "plot_level_curves": lambda p, i: contours(p, i, labeled=True),
        "plot_limit_marker": limit_marker,
        "plot_number_line": number_line,
        "plot_number_line_point": number_line_point,
        "plot_parametric_curve": parametric_curve,
        "plot_implicit_region": implicit_region,
        "plot_polar_area": polar_area,
        "plot_polar_curve": polar_curve,
        "plot_polar_plane": polar_plane,
        "plot_riemann_rectangles": riemann,
        "plot_secant_slope_group": lambda p, i: slope_group(p, i, tangent=False),
        "plot_slope_field": slope_field,
        "plot_stream_lines": stream_lines,
        "plot_tangent_slope_group": lambda p, i: slope_group(p, i, tangent=True),
        "plot_taylor_polynomial": taylor,
        "plot_trapezoid_rule": trapezoid,
        "plot_vector_field": vector_field,
        "plot_volume_of_revolution": volume_of_revolution,
    }


PLOTTING_OBJECT_EMITTERS = _plot_emitters()
