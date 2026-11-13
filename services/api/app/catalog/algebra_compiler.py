from __future__ import annotations

from typing import Any

from .compiler import ObjectEmitter, _color, _input_id, _num, _var, _vector


_FIRST = _color("#58a6ff")
_SECOND = _color("#91d4bd")
_MUTED = _color("#aab6c6")


def _source(inputs: dict[str, str | list[str]], handle: str) -> str:
    return _var(_input_id(inputs, handle))


def _arrow(start: str, end: str, color: str) -> str:
    shape = f"Dot(_b, radius=0.065, color={color}) if np.allclose(_a, _b) else Arrow(_a, _b, buff=0, color={color})"
    return f"(lambda _a, _b: {shape})({start}, {end})"


def _group(*items: str) -> str:
    return f"VGroup({', '.join(items)})"


def _label(prefix: str, value: str, color: str, suffix: str = "") -> str:
    return f"MathTex({prefix!r} + format(float({value}), '.4g') + {suffix!r}, color={color}, font_size=34)"


def _draw(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    vector, color = _source(inputs, "vector"), _color(p["color"])
    if "axes" in inputs:
        axes = _source(inputs, "axes")
        return _arrow(f"{axes}.c2p(0, 0)", f"{axes}.c2p({vector}[0], {vector}[1])", color)
    return _arrow("ORIGIN", vector, color)


def _binary(p: dict[str, Any], inputs: dict[str, str | list[str]], *, operation: str) -> str:
    first, second = (_source(inputs, handle) for handle in ("left", "right"))
    color = _color(p["color"])
    if operation == "subtract":
        return _group(_arrow("ORIGIN", first, _FIRST), _arrow("ORIGIN", second, _SECOND), _arrow(second, first, color))
    if operation == "combine":
        first, second = f"({_num(p['first_factor'])} * {first})", f"({_num(p['second_factor'])} * {second})"
    total = f"{first} + {second}"
    return _group(_arrow("ORIGIN", first, _FIRST), _arrow(first, total, _SECOND), _arrow("ORIGIN", total, color))


def _scale(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    vector, color = _source(inputs, "vector"), _color(p["color"])
    return _group(_arrow("ORIGIN", vector, _FIRST), _arrow("ORIGIN", f"{_num(p['factor'])} * {vector}", color))


def _magnitude(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    vector, color = _source(inputs, "vector"), _color(p["color"])
    arrow = _arrow("ORIGIN", vector, _FIRST)
    label = _label(r"\|\mathbf{v}\| = ", f"np.linalg.norm({vector})", color)
    return f"(lambda _arrow: VGroup(_arrow, {label}.next_to(_arrow, UP, buff=0.15)))({arrow})"


def _normalize(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    vector, color = _source(inputs, "vector"), _color(p["color"])
    circle = f"Circle(radius=1, color={_MUTED}, stroke_width=1.8)"
    return _group(circle, _arrow("ORIGIN", vector, _FIRST), _arrow("ORIGIN", f"{vector} / np.linalg.norm({vector})", color))


def _projection(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    u, direction = (_source(inputs, handle) for handle in ("vector", "direction"))
    color = _color(p["color"])
    items = [_arrow("ORIGIN", u, _FIRST), _arrow("ORIGIN", direction, _SECOND), _arrow("ORIGIN", "_projection", color)]
    if p["show_perpendicular"]:
        items.append(f"*([] if np.allclose({u}, _projection) else [DashedLine({u}, _projection, color={_MUTED}, dash_length=0.12)])")
    expression = f"np.dot({u}, {direction}) / np.dot({direction}, {direction}) * {direction}"
    return f"(lambda _projection: {_group(*items)})({expression})"


def _cross(u: str, v: str) -> str:
    return f"({u}[0] * {v}[1] - {u}[1] * {v}[0])"


def _angle(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    u, v = (_source(inputs, handle) for handle in ("left", "right"))
    color = _color(p["color"])
    label = _label(r"\theta = ", "abs(_angle) / DEGREES", color, r"^\circ") + ".next_to(ORIGIN, DOWN, buff=0.35)"
    arc = f"*([] if abs(_angle) < 1e-8 else [Arc(radius=0.65, start_angle=np.arctan2({u}[1], {u}[0]), angle=_angle, color={color})])"
    diagram = _group(_arrow("ORIGIN", u, _FIRST), _arrow("ORIGIN", v, _SECOND), arc, label)
    return f"(lambda _angle: {diagram})(np.arctan2({_cross(u, v)}, np.dot({u}, {v})))"


def _dot(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    u, v = (_source(inputs, handle) for handle in ("left", "right"))
    color = _color(p["color"])
    arrows = _group(_arrow("ORIGIN", u, _FIRST), _arrow("ORIGIN", v, _SECOND))
    label = _label(r"\mathbf{u}\cdot\mathbf{v} = ", f"np.dot({u}, {v})", color)
    return f"(lambda _vectors: VGroup(_vectors, {label}.next_to(_vectors, UP, buff=0.15)))({arrows})"


def _parallelogram(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    u, v = (_source(inputs, handle) for handle in ("left", "right"))
    color = _color(p["color"])
    face = f"*([] if abs(_area) < 1e-8 else [Polygon(ORIGIN, {u}, {u} + {v}, {v}, color={color}, fill_color={color}, fill_opacity=0.24)])"
    label = f"{_label(r'A = ', 'abs(_area)', color)}.next_to(ORIGIN, DOWN, buff=0.3)"
    items = _group(face, _arrow("ORIGIN", u, _FIRST), _arrow("ORIGIN", v, _SECOND), label)
    return f"(lambda _area: {items})({_cross(u, v)})"


def _subspace(p: dict[str, Any], inputs: dict[str, str | list[str]], *, from_matrix: bool) -> str:
    color = _color(p["color"])
    if from_matrix:
        matrix = _source(inputs, "matrix")
        values = f"np.append({matrix}[:, 0], 0), np.append({matrix}[:, 1], 0)"
    else:
        values = ", ".join(_source(inputs, handle) for handle in ("left", "right"))
    plane = f"Rectangle(width=8, height=5, color={color}, fill_color={color}, fill_opacity=0.15)"
    direction = "(_u if np.linalg.norm(_u) > 1e-8 else _v)"
    line = f"(lambda _d: Line(-3.7 * _d, 3.7 * _d, color={color}, stroke_width=5))({direction} / np.linalg.norm({direction}))"
    zero = f"Dot(ORIGIN, radius=0.11, color={color})"
    geometry = f"({plane} if _rank == 2 else {line} if _rank == 1 else {zero})"
    label = _label(r"\mathrm{dim} = ", "_rank", color) + ".next_to(ORIGIN, DOWN, buff=0.45)"
    items = _group(geometry, _arrow("ORIGIN", "_u", _FIRST), _arrow("ORIGIN", "_v", _SECOND), label)
    return f"(lambda _u, _v: (lambda _rank: {items})(np.linalg.matrix_rank(np.column_stack((_u[:2], _v[:2])))))({values})"


def _transform(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    matrix, vector = (_source(inputs, handle) for handle in ("matrix", "vector"))
    return _group(_arrow("ORIGIN", vector, _FIRST), _arrow("ORIGIN", f"np.append({matrix} @ {vector}[:2], 0)", _color(p["color"])))


def _unit_square(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    matrix, color = _source(inputs, "matrix"), _color(p["color"])
    corners = ["ORIGIN", "RIGHT", "RIGHT + UP", "UP"]
    baseline = f"Polygon({', '.join(corners)}, color={_MUTED}, stroke_width=2)"
    transformed = [f"np.append({matrix} @ ({corner})[:2], 0)" for corner in corners]
    polygon = f"Polygon({', '.join(transformed)}, color={color}, fill_color={color}, fill_opacity=0.42)"
    degenerate = _group(_arrow("ORIGIN", transformed[1], color), _arrow("ORIGIN", transformed[3], _SECOND))
    return _group(baseline, f"({polygon} if np.linalg.matrix_rank({matrix}) == 2 else {degenerate})")


def _eigenvectors(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    matrix = _source(inputs, "matrix")
    color = _color(p["color"])
    groups = []
    for index, accent in enumerate((color, _SECOND)):
        vector = f"np.append(_system[1][:, {index}], 0)"
        label = _label(r"\lambda = ", f"_system[0][{index}]", accent)
        groups.append(f"(lambda _v: VGroup(Line(-2.1 * _v, 2.1 * _v, color={accent}, stroke_width=2), "
                      f"{_arrow('ORIGIN', '1.65 * _v', accent)}, {label}.next_to(2.0 * _v, UP, buff=0.13)))({vector})")
    return f"(lambda _system: {_group(*groups)})(np.linalg.eig({matrix}))"


def _matrix_result(p: dict[str, Any], inputs: dict[str, str | list[str]], *, operation: str) -> str:
    color = _color(p["color"])
    if operation == "product":
        left, right = (_source(inputs, handle) for handle in ("left", "right"))
        value, name = f"{left} @ {right}", "AB ="
    else:
        matrix = _source(inputs, "matrix")
        if operation == "transpose":
            value, name = f"{matrix}.T", "A^T ="
        elif operation == "inverse":
            value, name = f"np.linalg.inv({matrix})", "A^{-1} ="
        else:
            value, name = f"np.linalg.solve({matrix}, {_source(inputs, 'rhs')}[:2]).reshape(-1, 1)", r"\mathbf{x} ="
    entries = (f"Matrix(({value}).tolist(), element_to_mobject=lambda _entry: MathTex(format(float(_entry), '.4g'), "
               f"color={color}, font_size=36))")
    return f"VGroup(MathTex({name!r}, font_size=36, color={color}), {entries}).arrange(RIGHT, buff=0.3)"


ALGEBRA_OBJECT_EMITTERS: dict[str, ObjectEmitter] = {
    "algebra_vector_value": lambda p, i: _vector(p["coordinates"]),
    "algebra_matrix_value": lambda p, i: f"np.array({p['entries']!r}, dtype=float)",
    "algebra_draw_vector": _draw,
    "algebra_add_vectors": lambda p, i: _binary(p, i, operation="add"),
    "algebra_subtract_vectors": lambda p, i: _binary(p, i, operation="subtract"),
    "algebra_linear_combination": lambda p, i: _binary(p, i, operation="combine"),
    "algebra_scale_vector": _scale,
    "algebra_vector_magnitude": _magnitude,
    "algebra_normalize_vector": _normalize,
    "algebra_project_vector": _projection,
    "algebra_angle_between": _angle,
    "algebra_dot_product": _dot,
    "algebra_parallelogram_area": _parallelogram,
    "algebra_span": lambda p, i: _subspace(p, i, from_matrix=False),
    "algebra_column_space": lambda p, i: _subspace(p, i, from_matrix=True),
    "algebra_transform_vector": _transform,
    "algebra_unit_square_image": _unit_square,
    "algebra_eigenvector_diagram": _eigenvectors,
    "algebra_matrix_product": lambda p, i: _matrix_result(p, i, operation="product"),
    "algebra_matrix_transpose": lambda p, i: _matrix_result(p, i, operation="transpose"),
    "algebra_matrix_inverse": lambda p, i: _matrix_result(p, i, operation="inverse"),
    "algebra_solve_system": lambda p, i: _matrix_result(p, i, operation="solve"),
    "algebra_matrix_determinant": lambda p, i: _label(r"\det(A) = ", f"np.linalg.det({_source(i, 'matrix')})", _color(p["color"])),
    "algebra_matrix_rank": lambda p, i: _label(r"\mathrm{rank}(A) = ", str(p["__matrix_rank__"]), _color(p["color"])),
}
