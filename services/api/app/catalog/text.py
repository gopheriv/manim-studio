from __future__ import annotations

"""Typed definitions for the text and annotation catalog family."""

from typing import Any

from .builders import COLOR, _node, _p, _port


def _text(component_id: str, name: str, description: str, kind: str,
          parameters: dict[str, Any], inputs: list[dict[str, Any]] | None = None,
          tags: list[str] | None = None, subcategory: str = "Typography") -> dict[str, Any]:
    return _node(component_id, name, "Text", description, kind, parameters,
                 inputs=inputs or [], tags=tags, subcategory=subcategory)


def _object_input(port_id: str = "object", label: str = "Object") -> list[dict[str, Any]]:
    return [_port(port_id, label, "mobject", required=True)]


_FORMULA = _p("formula", r"x^2", max_length=120)
_TEXT = _p("text", "A useful idea", max_length=180)
_COLOR = COLOR


TEXT_COMPONENTS = [
    _text("typography.arrow_annotation", "Arrow Annotation", "Attach a text note to a connected point or shape with a leader arrow.", "text_arrow_annotation",
          {"label": _TEXT, "direction": _p("enum", "right", options=["right", "left", "up", "down"]), "color": _COLOR},
          _object_input("target", "Target"), ["annotation", "leader", "arrow"]),
    _text("typography.axis_labels", "Axis Labels", "Add readable x and y labels to a connected coordinate system.", "text_axis_labels",
          {"x_label": _p("text", "x", max_length=32), "y_label": _p("text", "y", max_length=32), "color": _COLOR},
          [_port("axes", "Coordinate System", "mobject", required=True, requires_capabilities=["coordinate_system"])],
          ["axes", "labels", "coordinates"]),
    _text("typography.boxed_term", "Box a Term", "Draw an outline around one selected term of a connected matchable equation.", "text_boxed_term",
          {"term_index": _p("integer", 0, min=0, max=40), "buff": _p("number", 0.08, min=0, max=0.5), "color": _COLOR},
          [_port("equation", "Matchable Equation", "mobject", required=True, requires_capabilities=["matchable_equation"])], ["equation", "term", "box"]),
    _text("typography.brace_label", "Brace with Label", "Place a brace and a label around a connected object.", "text_brace_label",
          {"label": {**_TEXT, "tex": True}, "direction": _p("enum", "down", options=["up", "down", "left", "right"]), "color": _COLOR},
          _object_input(), ["brace", "label", "measurement"]),
    _text("typography.bullet_list", "Bulleted List", "Lay out a short list of learning points with aligned bullet markers.", "text_bullet_list",
          {"items": _p("text_list", ["First idea", "Second idea"], min_items=2, max_items=8, max_length=100),
           "font_size": _p("integer", 32, min=14, max=56), "color": _COLOR},
          tags=["list", "lesson", "bullets"]),
    _text("typography.callout", "Callout", "Place a compact note beside a connected object and point back to it.", "text_callout",
          {"text": _TEXT, "direction": _p("enum", "right", options=["right", "left", "up", "down"]), "color": _COLOR},
          _object_input("target", "Target"), ["note", "annotation", "callout"]),
    _text("typography.caption", "Caption", "Place a readable caption along the lower edge of the scene.", "text_caption",
          {"text": _TEXT, "font_size": _p("integer", 24, min=12, max=42), "color": _COLOR},
          tags=["caption", "subtitle", "lower third"]),
    _text("typography.code", "Code Snippet", "Show a short, syntax-highlighted code excerpt without executing it.", "text_code",
          {"code": _p("text", "def square(x):\n    return x * x", max_length=600),
           "language": _p("enum", "python", options=["python", "javascript", "text"]),
           "color": _COLOR}, tags=["code", "programming", "snippet"]),
    _text("typography.coordinate_label", "Coordinate Label", "Label a data coordinate on a connected coordinate system.", "text_coordinate_label",
          {"x": _p("number", 2, min=-20, max=20), "y": _p("number", 1, min=-20, max=20),
           "label": _p("text", "P", max_length=32), "direction": _p("enum", "up", options=["up", "down", "left", "right"]), "color": _COLOR},
          [_port("axes", "Coordinate System", "mobject", required=True, requires_capabilities=["coordinate_system"])],
          ["point", "coordinates", "label"]),
    _text("typography.decimal_number", "Decimal Number", "Show a number with a selected decimal precision and optional sign.", "text_decimal_number",
          {"value": _p("number", 3.1416, min=-100000, max=100000), "decimal_places": _p("integer", 2, min=0, max=6),
           "include_sign": _p("boolean", False), "color": _COLOR}, tags=["decimal", "number", "precision"]),
    _text("typography.formula_substitution", "Substitution Layout", "Arrange a before formula, substitution arrow, and after formula in one row.", "text_formula_substitution",
          {"before": _FORMULA, "after": _p("formula", r"4", max_length=120), "color": _COLOR},
          tags=["substitution", "equation", "algebra"]),
    _text("typography.highlight_term", "Highlight Formula Term", "Emphasize one selected term with a translucent highlight fill.", "text_highlight_term",
          {"term_index": _p("integer", 0, min=0, max=40), "opacity": _p("number", 0.25, min=0.05, max=0.75), "color": _p("color", "#f1c27d")},
          [_port("equation", "Matchable Equation", "mobject", required=True, requires_capabilities=["matchable_equation"])], ["equation", "highlight", "term"]),
    _text("typography.integer", "Integer Label", "Show an integer value with an optional positive sign.", "text_integer",
          {"value": _p("integer", 12, min=-100000, max=100000), "include_sign": _p("boolean", False), "color": _COLOR},
          tags=["integer", "number", "label"]),
    _text("typography.legend", "Plot Legend", "Pair colored markers with series names in a compact plot key.", "text_legend",
          {"labels": _p("text_list", ["f(x)", "g(x)"], min_items=1, max_items=8, max_length=48),
           "colors": _p("color_list", ["#58a6ff", "#f1c27d"], min_items=1, max_items=8),
           "font_size": _p("integer", 22, min=12, max=40)}, tags=["plot", "legend", "key"]),
    _text("typography.line_label", "Line Label", "Attach a label at a selected position along a connected path.", "text_line_label",
          {"label": _TEXT, "alpha": _p("number", 0.5, min=0, max=1), "direction": _p("enum", "up", options=["up", "down", "left", "right"]), "color": _COLOR},
          _object_input("line", "Line or Path"), ["line", "path", "label"]),
    _text("typography.markup_text", "Markup Text", "Render short text with Manim's supported span markup and styling.", "text_markup",
          {"markup": _p("text", '<span foreground="#58a6ff">Styled</span> text', max_length=300), "font_size": _p("integer", 32, min=14, max=56), "color": _COLOR},
          tags=["markup", "rich text", "style"]),
    _text("typography.matrix_entry_label", "Matrix Entry Label", "Draw a matrix and frame a selected row and column entry.", "text_matrix_entry_label",
          {"entries": _p("matrix", [[1, 2], [3, 4]], min_rows=1, max_rows=8, min_cols=1, max_cols=8, min_value=-999, max_value=999),
           "row": _p("integer", 0, min=0, max=7), "column": _p("integer", 0, min=0, max=7), "color": _COLOR},
          tags=["matrix", "entry", "linear algebra"]),
    _text("typography.mobject_table", "Object Table", "Arrange connected objects in the rows and columns of a table.", "text_mobject_table",
          {"columns": _p("integer", 2, min=1, max=6)},
          [_port("objects", "Objects", "mobject", required=True, multiple=True)], ["table", "grid", "objects"]),
    _text("typography.number_line_labels", "Number Line Labels", "Draw a number line and place selected numeric labels beneath its ticks.", "text_number_line_labels",
          {"minimum": _p("number", -3, min=-20, max=0), "maximum": _p("number", 3, min=0, max=20),
           "values": _p("number_list", [-2, 0, 2], min_items=1, max_items=12, min_value=-20, max_value=20), "color": _COLOR},
          tags=["number line", "ticks", "labels"]),
    _text("typography.overline", "Overline", "Place an overline above a connected object or text label.", "text_overline",
          {"buff": _p("number", 0.08, min=0, max=0.5), "color": _COLOR}, _object_input(), ["overline", "annotation"]),
    _text("typography.paragraph", "Paragraph", "Set a short paragraph with explicit line breaks and alignment.", "text_paragraph",
          {"lines": _p("text_list", ["A clear statement.", "A second supporting thought."], min_items=1, max_items=8, max_length=120),
           "alignment": _p("enum", "left", options=["left", "center", "right"]), "font_size": _p("integer", 30, min=14, max=52), "color": _COLOR},
          tags=["paragraph", "copy", "text layout"]),
    _text("typography.point_label", "Point Label", "Place a text label next to a connected point or object.", "text_point_label",
          {"label": _TEXT, "direction": _p("enum", "up", options=["up", "down", "left", "right"]), "buff": _p("number", 0.15, min=0, max=1), "color": _COLOR},
          _object_input("point", "Point or Object"), ["point", "label", "coordinates"]),
    _text("typography.select_tex_part", "Select Formula Part", "Extract one indexed term from a connected matchable equation.", "text_select_tex_part",
          {"term_index": _p("integer", 0, min=0, max=40)},
          [_port("equation", "Matchable Equation", "mobject", required=True, requires_capabilities=["matchable_equation"])], ["math", "term", "selection"]),
    _text("typography.table", "Math Table", "Create a bounded rectangular table whose entries are rendered as mathematics.", "text_math_table",
          {"entries": _p("text_matrix", [["x", "y"], ["0", "1"]], min_rows=1, max_rows=8, min_cols=1, max_cols=8, max_length=48, tex=True),
           "color": _COLOR}, tags=["table", "math", "data"]),
    _text("typography.title", "Title", "Create a prominent scene title with a configurable underline.", "text_title",
          {"text": _p("text", "A New Idea", max_length=100), "include_underline": _p("boolean", True), "color": _COLOR},
          tags=["title", "heading", "scene"]),
    _text("typography.underline", "Underline", "Draw an underline that tracks the size of a connected object.", "text_underline",
          {"buff": _p("number", 0.08, min=0, max=0.5), "color": _COLOR}, _object_input(), ["underline", "emphasis"]),
]


TEXT_MANIM_SYMBOLS = {
    "typography.arrow_annotation": ("Text", "Arrow"),
    "typography.axis_labels": ("Axes.get_x_axis_label", "Axes.get_y_axis_label", "Text"),
    "typography.boxed_term": ("SurroundingRectangle",),
    "typography.brace_label": ("BraceLabel",),
    "typography.bullet_list": ("BulletedList",),
    "typography.callout": ("Text", "Arrow"),
    "typography.caption": ("Text", "Mobject.to_edge"),
    "typography.code": ("Code",),
    "typography.coordinate_label": ("CoordinateSystem.c2p", "Text"),
    "typography.decimal_number": ("DecimalNumber",),
    "typography.formula_substitution": ("MathTex", "Arrow"),
    "typography.highlight_term": ("SurroundingRectangle", "VMobject.set_fill"),
    "typography.integer": ("Integer",),
    "typography.legend": ("Dot", "Text", "VGroup.arrange"),
    "typography.line_label": ("VMobject.point_from_proportion", "Text"),
    "typography.markup_text": ("MarkupText",),
    "typography.matrix_entry_label": ("Matrix", "Matrix.get_entries", "SurroundingRectangle"),
    "typography.mobject_table": ("MobjectTable",),
    "typography.number_line_labels": ("NumberLine", "NumberLine.number_to_point", "DecimalNumber"),
    "typography.overline": ("Underline", "Mobject.rotate"),
    "typography.paragraph": ("Paragraph",),
    "typography.point_label": ("Text", "Mobject.next_to"),
    "typography.select_tex_part": ("MathTex", "Mobject.__getitem__"),
    "typography.table": ("MathTable",),
    "typography.title": ("Title",),
    "typography.underline": ("Underline",),
}

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
TEXT_PRESENTATION: dict[str, dict] = {
    "typography.arrow_annotation": {"parameters": {
        "label": {"label": "Note", "help": "Text of the note."},
        "direction": {"help": "Side of the target where the note is placed."}}},
    "typography.boxed_term": {"parameters": {"buff": {"label": "Padding", "help": "Space between the term and the box."}}},
    "typography.brace_label": {"parameters": {
        "label": {"help": "Label beside the brace, typeset as math."},
        "direction": {"help": "Side of the object the brace sits on."}}},
    "typography.callout": {"parameters": {
        "text": {"label": "Note", "help": "Text of the note."},
        "direction": {"help": "Side of the target where the note is placed."}}},
    "typography.code": {"parameters": {"color": {"help": "Not used: the code keeps its syntax-highlighting colors."}}},
    "typography.coordinate_label": {"summary": ["label", "x", "y"], "parameters": {
        "x": {"help": "x-coordinate of the point, in the axes' units.", "unit": "axis units"},
        "y": {"help": "y-coordinate of the point, in the axes' units.", "unit": "axis units"},
        "label": {"help": "Text beside the dot, for example (1, 1)."},
        "direction": {"help": "Side of the dot where the label is placed."}}},
    "typography.legend": {"parameters": {
        "labels": {"help": "Name of each series, in order."},
        "colors": {"help": "Color of each series' marker, in the same order as the labels."}}},
    "typography.line_label": {"parameters": {"direction": {"help": "Side of the line where the label is placed."}}},
    "typography.matrix_entry_label": {"parameters": {"color": {"help": "Color of the frame around the selected entry."}}},
    "typography.mobject_table": {"parameters": {
        "columns": {"help": "Objects per row. Connected objects fill the table row by row.", "group": "Shape"}}},
    "typography.number_line_labels": {"parameters": {
        "values": {"label": "Labelled values", "help": "Numbers written under the line. Each must lie within its range."}}},
    "typography.overline": {"parameters": {"buff": {"help": "Space between the object and the line."}}},
    "typography.underline": {"parameters": {"buff": {"help": "Space between the object and the line."}}},
    "typography.point_label": {"parameters": {
        "label": {"help": "Short name shown beside the point."},
        "direction": {"help": "Side of the point where the label is placed."}}},
}
