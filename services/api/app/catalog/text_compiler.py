from __future__ import annotations

from typing import Any

from .compiler import ObjectEmitter, _color, _direction, _input_id, _num, _var, _vector


def _text_emitters() -> dict[str, ObjectEmitter]:
    def single_input(inputs: dict[str, str | list[str]], name: str = "object") -> str:
        return _var(_input_id(inputs, name))

    def arrow_annotation(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        target = single_input(inputs, "target")
        direction = _direction(parameters["direction"])
        label = f"Text({parameters['label']!r}, color={_color(parameters['color'])}).next_to({target}, {direction}, buff=0.25)"
        return (f"(lambda _note: VGroup(_note, Arrow(_note.get_center(), {target}.get_center(), "
                f"buff=0.08, color={_color(parameters['color'])})))({label})")

    def axis_labels(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        axes = single_input(inputs, "axes")
        x_label = f"Text({parameters['x_label']!r}, color={_color(parameters['color'])})"
        y_label = f"Text({parameters['y_label']!r}, color={_color(parameters['color'])})"
        return f"VGroup({axes}.get_x_axis_label({x_label}), {axes}.get_y_axis_label({y_label}))"

    def boxed_term(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        equation = single_input(inputs, "equation")
        return (f"SurroundingRectangle({equation}[{int(parameters['term_index'])}], "
                f"buff={_num(parameters['buff'])}, color={_color(parameters['color'])})")

    def brace_label(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        direction = _direction(parameters["direction"])
        return (f"BraceLabel({single_input(inputs)}, {parameters['label']!r}, "
                f"brace_direction={direction}, color={_color(parameters['color'])})")

    def bullet_list(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        items = ", ".join(repr(item) for item in parameters["items"])
        return (f"BulletedList({items}, font_size={int(parameters['font_size'])}, "
                f"color={_color(parameters['color'])})")

    def callout(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        target = single_input(inputs, "target")
        direction = _direction(parameters["direction"])
        label = f"Text({parameters['text']!r}, color={_color(parameters['color'])}).next_to({target}, {direction}, buff=0.35)"
        return (f"(lambda _note: VGroup(_note, Arrow(_note.get_center(), {target}.get_center(), "
                f"buff=0.08, color={_color(parameters['color'])})))({label})")

    def caption(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        return (f"Text({parameters['text']!r}, font_size={int(parameters['font_size'])}, color={_color(parameters['color'])})"
                f".to_edge(DOWN, buff=0.25)")

    def code(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        return (f"Code(code_string={parameters['code']!r}, language={parameters['language']!r}, "
                "background='window', add_line_numbers=False)")

    def coordinate_label(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        axes = single_input(inputs, "axes")
        point = f"{axes}.c2p({_num(parameters['x'])}, {_num(parameters['y'])})"
        direction = _direction(parameters["direction"])
        dot = f"Dot({point}, color={_color(parameters['color'])})"
        label = f"Text({parameters['label']!r}, color={_color(parameters['color'])})"
        return f"VGroup({dot}, {label}.next_to({point}, {direction}, buff=0.12))"

    def decimal_number(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        return (f"DecimalNumber({_num(parameters['value'])}, num_decimal_places={int(parameters['decimal_places'])}, "
                f"include_sign={parameters['include_sign']!r}, color={_color(parameters['color'])})")

    def formula_substitution(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        before = f"MathTex({parameters['before']!r}, color={_color(parameters['color'])})"
        after = f"MathTex({parameters['after']!r}, color={_color(parameters['color'])})"
        return f"VGroup({before}, Arrow(RIGHT), {after}).arrange(RIGHT, buff=0.35).scale(0.8)"

    def highlight_term(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        equation = single_input(inputs, "equation")
        color = _color(parameters["color"])
        return (f"SurroundingRectangle({equation}[{int(parameters['term_index'])}], color={color}, buff=0.08)"
                f".set_fill({color}, opacity={_num(parameters['opacity'])})")

    def integer(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        return (f"Integer({int(parameters['value'])}, include_sign={parameters['include_sign']!r}, "
                f"color={_color(parameters['color'])})")

    def legend(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        pairs = zip(parameters["labels"], parameters["colors"])
        rows = [f"VGroup(Line(LEFT * 0.22, RIGHT * 0.22, color={_color(color)}, stroke_width=4), "
                f"Text({label!r}, font_size={int(parameters['font_size'])})).arrange(RIGHT, buff=0.16)"
                for label, color in pairs]
        return f"VGroup({', '.join(rows)}).arrange(DOWN, aligned_edge=LEFT, buff=0.18)"

    def line_label(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        line = single_input(inputs, "line")
        point = f"{line}.point_from_proportion({_num(parameters['alpha'])})"
        direction = _direction(parameters["direction"])
        return (f"Text({parameters['label']!r}, color={_color(parameters['color'])})"
                f".next_to({point}, {direction}, buff=0.12)")

    def markup_text(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        return (f"MarkupText({parameters['markup']!r}, font_size={int(parameters['font_size'])}, "
                f"color={_color(parameters['color'])})")

    def matrix_entry_label(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        entries = repr(parameters["entries"])
        cols = len(parameters["entries"][0])
        index = int(parameters["row"]) * cols + int(parameters["column"])
        matrix = f"Matrix({entries})"
        return (f"(lambda _matrix: VGroup(_matrix, SurroundingRectangle(_matrix.get_entries()[{index}], "
                f"color={_color(parameters['color'])}, buff=0.08)))({matrix})")

    def mobject_table(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        values = inputs.get("objects", [])
        sources = values if isinstance(values, list) else [values]
        columns = int(parameters["columns"])
        cells = [_var(source) + ".copy()" for source in sources]
        rows = ["[" + ", ".join(cells[i:i + columns]) + "]" for i in range(0, len(cells), columns)]
        return f"MobjectTable([{', '.join(rows)}])"

    def number_line_labels(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        values = ", ".join(_num(value) for value in parameters["values"])
        number_line = (f"NumberLine(x_range=[{_num(parameters['minimum'])}, {_num(parameters['maximum'])}, 1], "
                       "include_numbers=False, include_ticks=True)")
        labels = (f"[DecimalNumber(value, num_decimal_places=1, color={_color(parameters['color'])})"
                  f".next_to(_line.number_to_point(value), DOWN, buff=0.12) for value in [{values}]]")
        return f"(lambda _line: VGroup(_line, *{labels}))({number_line})"

    def overline(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        return (f"Underline({single_input(inputs)}, buff={_num(parameters['buff'])}, "
                f"color={_color(parameters['color'])}).rotate(PI)")

    def paragraph(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        lines = ", ".join(repr(line) for line in parameters["lines"])
        return (f"Paragraph({lines}, alignment={parameters['alignment']!r}, "
                f"font_size={int(parameters['font_size'])}, color={_color(parameters['color'])})")

    def point_label(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        point = single_input(inputs, "point")
        direction = _direction(parameters["direction"])
        return (f"Text({parameters['label']!r}, color={_color(parameters['color'])})"
                f".next_to({point}, {direction}, buff={_num(parameters['buff'])})")

    def select_tex_part(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        equation = single_input(inputs, "equation")
        return f"{equation}[{int(parameters['term_index'])}].copy()"

    def math_table(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        return (f"MathTable({parameters['entries']!r}, element_to_mobject_config={{'color': "
                f"{_color(parameters['color'])}}})")

    def title(parameters: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
        return (f"Title({parameters['text']!r}, include_underline={parameters['include_underline']!r}, "
                f"color={_color(parameters['color'])})")

    def underline(parameters: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
        return (f"Underline({single_input(inputs)}, buff={_num(parameters['buff'])}, "
                f"color={_color(parameters['color'])})")

    return {
        "text_arrow_annotation": arrow_annotation,
        "text_axis_labels": axis_labels,
        "text_boxed_term": boxed_term,
        "text_brace_label": brace_label,
        "text_bullet_list": bullet_list,
        "text_callout": callout,
        "text_caption": caption,
        "text_code": code,
        "text_coordinate_label": coordinate_label,
        "text_decimal_number": decimal_number,
        "text_formula_substitution": formula_substitution,
        "text_highlight_term": highlight_term,
        "text_integer": integer,
        "text_legend": legend,
        "text_line_label": line_label,
        "text_markup": markup_text,
        "text_matrix_entry_label": matrix_entry_label,
        "text_mobject_table": mobject_table,
        "text_number_line_labels": number_line_labels,
        "text_overline": overline,
        "text_paragraph": paragraph,
        "text_point_label": point_label,
        "text_select_tex_part": select_tex_part,
        "text_math_table": math_table,
        "text_title": title,
        "text_underline": underline,
    }


TEXT_OBJECT_EMITTERS = _text_emitters()
