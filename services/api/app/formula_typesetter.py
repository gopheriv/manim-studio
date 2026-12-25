r"""Formulas without LaTeX: a small typesetter for the math subset this studio accepts (see formula_tex.py).

Manim turns every formula, number, title and matrix bracket into an SVG through one function, tex_to_svg_file(). When
an author chooses built-in formulas, the launcher answers that call from here. The SVG has the structure dvisvgm would
produce (one path per glyph, the same <g id> groups, the same units), so sizes, colours by part and matching
transforms behave the same. Spacing and positions follow the rules of TeX's math mode; the letters come from a math
font of this computer, so they look different from LaTeX's Computer Modern.

Runs inside the render process and imports nothing from the application."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cairo

VERSION = "m2m.formulas.v1"
EM = 9.96264  # A 10 pt font in dvisvgm's units.
MATH_FONTS = ("Cambria Math", "STIX Two Math", "Latin Modern Math", "TeX Gyre Termes Math", "Noto Sans Math", "DejaVu Serif")
TEXT_FONTS = ("Cambria", "STIX Two Text", "Latin Modern Roman", "TeX Gyre Termes", "Noto Serif", "DejaVu Serif")

RULE = .045
SIZES = {"D": 1.0, "T": 1.0, "S": .7, "SS": .5}
SMALLER = {"D": "S", "T": "S", "S": "SS", "SS": "SS"}

_CLASSES = ("ord", "op", "bin", "rel", "open", "close", "punct", "inner")
# Space between neighbours in TeX's order; negative values disappear in sub- and superscripts.
_SPACING = {
    "ord": (0, 1, -2, -3, 0, 0, 0, -1), "op": (1, 1, 0, -3, 0, 0, 0, -1), "bin": (-2, -2, 0, 0, -2, 0, 0, -2),
    "rel": (-3, -3, 0, 0, -3, 0, 0, -3), "open": (0,) * 8, "close": (0, 1, -2, -3, 0, 0, 0, -1),
    "punct": (-1, -1, 0, -1, -1, -1, -1, -1), "inner": (-1, 1, -2, -3, -1, 0, -1, -1),
}
_MU = {0: 0.0, 1: 3 / 18, 2: 4 / 18, 3: 5 / 18}

_GREEK = dict(zip(
    "alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi rho varrho "
    "sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega".split(),
    "αβγδϵεζηθϑικλμνξπϖρϱσςτυϕφχψωΓΔΘΛΞΠΣΥΦΨΩ", strict=True))
_SYMBOLS: dict[str, tuple[str, str]] = {
    **{name: (character, "ord") for name, character in _GREEK.items()},
    **{name: (character, "ord") for name, character in {
        "partial": "∂", "nabla": "∇", "infty": "∞", "emptyset": "∅", "forall": "∀", "exists": "∃", "angle": "∠", "prime": "′",
        "vert": "|", "ell": "ℓ", "hbar": "ℏ", "degree": "°", "%": "%", "$": "$", "&": "&", "#": "#", "_": "_", "vdots": "⋮"}.items()},
    **{name: (character, "rel") for name, character in {
        "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠", "approx": "≈", "equiv": "≡", "sim": "∼", "simeq": "≃",
        "cong": "≅", "propto": "∝", "ll": "≪", "gg": "≫", "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔",
        "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔", "implies": "⟹", "iff": "⟺", "mapsto": "↦", "in": "∈",
        "notin": "∉", "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇", "perp": "⊥", "parallel": "∥", "mid": "|"}.items()},
    **{name: (character, "bin") for name, character in {
        "cdot": "⋅", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "ast": "∗", "star": "⋆", "circ": "∘", "cup": "∪", "cap": "∩",
        "setminus": "∖"}.items()},
    **{name: (character, "inner") for name, character in {"ldots": "…", "dots": "…", "cdots": "⋯", "ddots": "⋱"}.items()},
}
_CHARACTERS = {"-": ("−", "bin"), "+": ("+", "bin"), "*": ("∗", "bin"), "=": ("=", "rel"), "<": ("<", "rel"), ">": (">", "rel"),
               ":": (":", "rel"), ",": (",", "punct"), ";": (";", "punct"), "(": ("(", "open"), "[": ("[", "open"),
               ")": (")", "close"), "]": ("]", "close"), "!": ("!", "close"), "?": ("?", "close")}
_DELIMITERS = {"(": "(", ")": ")", "[": "[", "]": "]", "/": "/", "|": "|", "<": "⟨", ">": "⟩", ".": "", "\\{": "{", "\\}": "}", "\\|": "‖",
               "\\vert": "|", "\\lvert": "|", "\\rvert": "|", "\\mid": "|", "\\langle": "⟨", "\\rangle": "⟩", "\\lfloor": "⌊",
               "\\rfloor": "⌋", "\\lceil": "⌈", "\\rceil": "⌉", "\\lbrace": "{", "\\rbrace": "}", "\\Vert": "‖"}
_OPENING = {"\\{", "\\lvert", "\\langle", "\\lfloor", "\\lceil", "\\lbrace"}
_CLOSING = {"\\}", "\\rvert", "\\rangle", "\\rfloor", "\\rceil", "\\rbrace"}
_FUNCTIONS = frozenset("sin cos tan sec csc cot arcsin arccos arctan sinh cosh tanh log ln lg exp deg".split())
_LIMIT_FUNCTIONS = {name: name for name in "lim max min sup inf det gcd".split()} | {"limsup": "lim sup", "liminf": "lim inf"}
_LARGE = {"sum": ("∑", 1.4), "prod": ("∏", 1.4), "int": ("∫", 1.95), "iint": ("∬", 1.95), "iiint": ("∭", 1.95), "oint": ("∮", 1.95)}
_SPACES = {"\\,": 3, "\\:": 4, "\\>": 4, "\\;": 5, "\\!": -3, "\\ ": 6, "~": 6, "\\quad": 18, "\\qquad": 36}
_FONTS = {"mathrm": "rm", "mathbf": "bf", "mathit": "it", "mathsf": "sf", "mathcal": "cal", "mathbb": "bb", "boldsymbol": "bf"}
_TEXT_FONTS = {"text": "rm", "textrm": "rm", "textbf": "bf", "textit": "it", "emph": "it", "textsf": "sf", "mbox": "rm"}
_ACCENTS = frozenset({"hat", "tilde", "vec", "dot", "ddot", "bar"})
_BIG = {"big": 1.2, "Big": 1.8, "bigg": 2.4, "Bigg": 3.0}
_MATRICES = {"matrix": "..", "array": "..", "pmatrix": "()", "bmatrix": "[]", "vmatrix": "||", "cases": "{.", "aligned": ".."}
_TEXT_ESCAPES = {"textbackslash": "\\", "textasciitilde": "~", "textasciicircum": "^", "textbar": "|", "textless": "<",
                 "textgreater": ">", "textdegree": "°", "ldots": "…", "dots": "…", "textquotesingle": "'", "textemdash": "—", "textendash": "–"}
_TOKEN = re.compile(r"\\special\{dvisvgm:raw ([^}]*)\}|\\[A-Za-z]+\*?|\\.|\s+|.", re.DOTALL)
_IDENTIFIER = re.compile(r"id='([A-Za-z0-9_-]+)'")


class FormulaUnsupported(ValueError):
    """This formula needs real LaTeX."""


# Drawing --------------------------------------------------------------------------------------------------------------
@dataclass
class Box:
    """Something typeset. One em is 1; y points down and the baseline is y = 0. Parts keep the order of the source."""
    width: float = 0.0
    height: float = 0.0
    depth: float = 0.0
    parts: list[tuple[Any, ...]] = field(default_factory=list)
    italic: float = 0.0  # How far the top right corner leans over the width.
    character: bool = False

    def placed(self, dx: float = 0.0, dy: float = 0.0, sx: float = 1.0, sy: float | None = None) -> list[tuple[Any, ...]]:
        sy = sx if sy is None else sy
        result: list[tuple[Any, ...]] = []
        for part in self.parts:
            if part[0] == "path":
                _, data, (a, d, e, f) = part
                result.append(("path", data, (a * sx, d * sy, e * sx + dx, f * sy + dy)))
            elif part[0] == "rect":
                _, x, y, width, height = part
                result.append(("rect", x * sx + dx, y * sy + dy, width * sx, height * sy))
            else:
                result.append(part)
        return result

    def scaled(self, size: float) -> Box:
        if size == 1:
            return self
        return Box(self.width * size, self.height * size, self.depth * size, self.placed(sx=size), self.italic * size, self.character)


def _polygon(*points: tuple[float, float]) -> tuple[Any, ...]:
    return ("path", (("M", *points[0]), *(("L", *point) for point in points[1:]), ("Z",)), (1.0, 1.0, 0.0, 0.0))


def _beside(boxes: list[Box]) -> Box:
    result = Box()
    for box in boxes:
        result.parts += box.placed(result.width)
        result.width += box.width
        result.height, result.depth = max(result.height, box.height), max(result.depth, box.depth)
    return result


class Glyphs:
    """Outlines of single characters from the fonts of this computer, without hinting."""

    def __init__(self, math: str, text: str) -> None:
        self.math, self.text = math, text
        self._cache: dict[tuple[str, str], Box] = {}
        self._context = cairo.Context(cairo.RecordingSurface(cairo.CONTENT_ALPHA, None))
        options = cairo.FontOptions()
        options.set_hint_style(cairo.HINT_STYLE_NONE)
        options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        self._context.set_font_options(options)
        minus = self.get("−", "math")
        self.axis = (minus.height - minus.depth) / 2
        self.x_height = self.get("x", "rm").height

    def get(self, character: str, variant: str) -> Box:
        key = (character, variant)
        if key not in self._cache:
            self._cache[key] = self._outline(character, variant)
        return self._cache[key]

    def _outline(self, character: str, variant: str) -> Box:
        size, context = 1000.0, self._context
        family = {"math": self.math, "sf": "Segoe UI" if self.math == "Cambria Math" else "DejaVu Sans"}.get(variant, self.text)
        slant = cairo.FONT_SLANT_ITALIC if variant == "it" else cairo.FONT_SLANT_NORMAL
        context.select_font_face(family, slant, cairo.FONT_WEIGHT_BOLD if variant == "bf" else cairo.FONT_WEIGHT_NORMAL)
        context.set_font_size(size)
        extents = context.text_extents(character)
        context.new_path()
        context.move_to(0, 0)
        context.text_path(character)
        data = []
        for kind, points in context.copy_path():
            data.append(("MLCZ"[kind], *(value / size for value in points)))
        while data and data[-1][0] == "M":  # Cairo ends a text path by moving to the next origin.
            data.pop()
        context.new_path()
        right = (extents.x_bearing + extents.width) / size
        advance = max(extents.x_advance, 0) / size
        return Box(advance, -extents.y_bearing / size, (extents.height + extents.y_bearing) / size,
                   [("path", tuple(data), (1.0, 1.0, 0.0, 0.0))] if data else [],
                   max(right - advance, 0) if variant in {"it", "math"} else 0, True)


# Reading --------------------------------------------------------------------------------------------------------------
class Reader:
    """TeX source to a tree of (kind, ...) tuples."""

    def __init__(self, source: str) -> None:
        self.tokens = [match.group() for match in _TOKEN.finditer(source)]
        self.position = 0

    def peek(self) -> str | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def take(self) -> str:
        if self.position >= len(self.tokens):
            raise FormulaUnsupported("The formula ends too early.")
        self.position += 1
        return self.tokens[self.position - 1]

    def skip_spaces(self) -> None:
        while (token := self.peek()) is not None and token.isspace():
            self.position += 1

    @staticmethod
    def marker(token: str) -> tuple[Any, ...] | None:
        if not token.startswith("\\special{"):
            return None
        identifier = _IDENTIFIER.search(token)
        return ("open", identifier.group(1)) if identifier else ("close",)

    def raw(self) -> str:
        """The text of the next {group}."""
        self.skip_spaces()
        if self.peek() != "{":
            return self.take()
        self.take()
        depth, text = 1, ""
        while True:
            token = self.take()
            depth += {"{": 1, "}": -1}.get(token, 0)
            if depth == 0:
                return text
            text += token

    def argument(self) -> list[tuple[Any, ...]]:
        self.skip_spaces()
        markers = []
        while (token := self.peek()) is not None and (marker := self.marker(token)):
            markers.append(marker)
            self.take()
            self.skip_spaces()
        if token == "{":
            self.take()
            return [*markers, *self.row({"}"})]
        return [*markers, *self.atom()]

    def delimiter(self) -> str:
        self.skip_spaces()
        token = self.take()
        if token not in _DELIMITERS:
            raise FormulaUnsupported(f"{token} is not a delimiter.")
        return _DELIMITERS[token]

    def row(self, stop: set[str | None]) -> list[tuple[Any, ...]]:
        """Atoms up to one of the stop tokens, which is consumed."""
        nodes: list[tuple[Any, ...]] = []
        while True:
            self.skip_spaces()
            token = self.peek()
            if token in stop:
                if token is not None:
                    self.take()
                return nodes
            if token is None:
                raise FormulaUnsupported("The formula ends too early.")
            if token in {"^", "_", "'"}:
                self.scripts(nodes)
            elif token in {"\\limits", "\\nolimits"}:
                self.take()
                if nodes and nodes[-1][0] == "large":
                    nodes[-1] = (*nodes[-1][:3], token == "\\limits")
            else:
                nodes += self.atom()

    def scripts(self, nodes: list[tuple[Any, ...]]) -> None:
        primes = 0
        above: list[tuple[Any, ...]] = []
        below: list[tuple[Any, ...]] = []
        while (token := self.peek()) in {"^", "_", "'"}:
            self.take()
            if token == "'":
                primes += 1
            elif token == "^":
                above += self.argument()
            else:
                below += self.argument()
            self.skip_spaces()
        if nodes and nodes[-1][0] not in {"open", "close", "space"}:
            nodes.append(("scripts", nodes.pop(), above, below, primes))
        else:  # The base belongs to a group that has ended: take its size, draw it only once.
            base = next((node for node in reversed(nodes) if node[0] not in {"open", "close"}), None)
            nodes.append(("scripts", ("phantom", base), above, below, primes))

    def rows(self, stop: str) -> list[list[list[tuple[Any, ...]]]]:
        table, line = [], []
        while True:
            start = self.position
            line.append(self.row({"&", "\\\\", stop}))
            ended_by = self.tokens[self.position - 1] if self.position > start else None
            if ended_by == "&":
                continue
            table.append(line)
            line = []
            if ended_by == stop:
                self.raw()
                if not any(table[-1]):
                    table.pop()
                return table

    def atom(self) -> list[tuple[Any, ...]]:
        token = self.take()
        if marker := self.marker(token):
            return [marker]
        if token == "{":
            return [("group", self.row({"}"}))]
        if token in _SPACES:
            return [("space", _SPACES[token] / 18)]
        if token.isspace():
            return self.atom()
        if not token.startswith("\\"):
            if token in _CHARACTERS:
                character, kind = _CHARACTERS[token]
                return [("symbol", character, kind, "math")]
            return [("symbol", token, "ord", "it" if token.isalpha() else "math")]
        name = token[1:].rstrip("*")
        if name in _SYMBOLS:
            character, kind = _SYMBOLS[name]
            return [("symbol", character, kind, "greek" if name in _GREEK and name[0].islower() else "math")]
        if name in _FUNCTIONS:
            return [("function", name, False)]
        if name in _LIMIT_FUNCTIONS:
            return [("function", _LIMIT_FUNCTIONS[name], True)]
        if name == "operatorname":
            return [("function", re.sub(r"\\[,;: ]", " ", self.raw()), token.endswith("*"))]
        if name in _LARGE:
            return [("large", *_LARGE[name], name in {"sum", "prod"})]
        if name in {"frac", "dfrac", "tfrac", "binom"}:
            return [("fraction", name, self.argument(), self.argument())]
        if name == "sqrt":
            self.skip_spaces()
            index = None
            if self.peek() == "[":
                self.take()
                index = self.row({"]"})
            return [("root", index, self.argument())]
        if name == "left":
            left = self.delimiter()
            body = self.row({"\\right"})
            return [("fence", left, body, self.delimiter())]
        if name in _BIG:
            return [("big", self.delimiter(), _BIG[name])]
        if name in _FONTS:
            return [("font", _FONTS[name], self.argument())]
        if name in _TEXT_FONTS:
            return [("text", self.raw(), _TEXT_FONTS[name])]
        if name in _ACCENTS:
            return [("accent", name, self.argument())]
        if name in {"overline", "underline", "overbrace", "underbrace", "boxed", "phantom"}:
            return [(name, self.argument())]
        if name == "displaystyle":
            return [("style", "D")]
        if name == "textstyle":
            return [("style", "T")]
        if name == "begin":
            kind = self.raw()
            if kind not in _MATRICES:
                raise FormulaUnsupported(f"The {kind} environment needs LaTeX.")
            if kind == "array":
                self.raw()
            left, right = _MATRICES[kind]
            return [("table", kind, _DELIMITERS[left] if left != "{" else "{", self.rows("\\end"), _DELIMITERS[right])]
        if token in _DELIMITERS:
            kind = "open" if token in _OPENING else "close" if token in _CLOSING else "ord"
            return [("symbol", _DELIMITERS[token], kind, "math")]
        raise FormulaUnsupported(f"{token} needs LaTeX.")


# Layout ---------------------------------------------------------------------------------------------------------------
class Typesetter:
    def __init__(self, glyphs: Glyphs) -> None:
        self.glyphs = glyphs

    def symbol(self, character: str, variant: str, font: str | None) -> Box:
        if font == "bb" and character in "CHNPQRZ":
            return self.glyphs.get({"C": "ℂ", "H": "ℍ", "N": "ℕ", "P": "ℙ", "Q": "ℚ", "R": "ℝ", "Z": "ℤ"}[character], "math")
        if font == "cal" and character.isascii() and character.isupper():
            exceptions = {"B": "ℬ", "E": "ℰ", "F": "ℱ", "H": "ℋ", "I": "ℐ", "L": "ℒ", "M": "ℳ", "R": "ℛ"}
            return self.glyphs.get(exceptions.get(character) or chr(0x1D49C + ord(character) - 65), "math")
        if font in {"rm", "bf", "sf", "it"} and (character.isalnum()):
            return self.glyphs.get(character, font)
        if variant in {"it", "greek"}:
            return self.glyphs.get(character, "it")
        return self.glyphs.get(character, "math")

    def words(self, text: str, variant: str) -> Box:
        boxes = []
        for character in text:
            glyph = self.glyphs.get(character, variant)
            boxes.append(Box(.25) if character == " " else glyph)
        return _beside(boxes)

    def row(self, nodes: list[tuple[Any, ...]], style: str, font: str | None = None) -> Box:
        result, previous = Box(), None
        classes = [self.kind(node) for node in nodes]
        for index, kind in enumerate(classes):  # A sign without something on both sides is not an operation.
            if kind == "bin":
                before = next((item for item in reversed(classes[:index]) if item), None)
                after = next((item for item in classes[index + 1:] if item), None)
                if before in {None, "bin", "op", "rel", "open", "punct"} or after in {None, "rel", "close", "punct"}:
                    classes[index] = "ord"
        for node, kind in zip(nodes, classes, strict=True):
            if node[0] in {"open", "close"}:
                result.parts.append(node)
                continue
            if node[0] == "space":
                result.width += node[1] * SIZES[style]
                continue
            if node[0] == "style":
                style = node[1]
                continue
            box = self.node(node, style, font)
            if previous is not None and kind is not None:
                space = _SPACING[previous][_CLASSES.index(kind)]
                if space > 0 or style in {"D", "T"}:
                    result.width += _MU[abs(space)] * SIZES[style]
            result.parts += box.placed(result.width)
            result.width += box.width
            result.height, result.depth = max(result.height, box.height), max(result.depth, box.depth)
            result.italic = box.italic
            previous = kind or previous
        visible = [node for node in nodes if node[0] not in {"open", "close"}]
        if len(visible) != 1:
            result.italic = 0
        elif visible[0][0] in {"symbol", "font", "group"}:
            result.character = self.is_character(visible[0])
        return result

    def is_character(self, node: tuple[Any, ...]) -> bool:
        if node[0] in {"font", "group"}:
            inner = [item for item in node[-1] if item[0] not in {"open", "close"}]
            return len(inner) == 1 and self.is_character(inner[0])
        return node[0] == "symbol"

    def kind(self, node: tuple[Any, ...]) -> str | None:
        name = node[0]
        if name in {"open", "close", "space", "style"}:
            return None
        if name == "symbol":
            return node[2]
        if name == "scripts":
            return self.kind(node[1]) if node[1][0] != "phantom" else "ord"
        return {"function": "op", "large": "op", "fence": "inner", "fraction": "inner"}.get(name, "ord")

    def centred(self, box: Box, style: str) -> Box:
        """Moved so that its middle lies on the math axis."""
        shift = (box.height - box.depth) / 2 - self.glyphs.axis * SIZES[style]
        return Box(box.width, box.height - shift, box.depth + shift, box.placed(0, shift), box.italic)

    def fence(self, character: str, extent: float, style: str) -> Box:
        """A delimiter that reaches at least `extent` above and below the math axis."""
        size = SIZES[style]
        if not character:
            return Box(.12 * size)
        glyph = self.centred(self.glyphs.get("|" if character == "‖" else character, "math").scaled(size), style)
        total, natural = 2 * extent, glyph.height + glyph.depth
        axis = self.glyphs.axis * size
        if character == "‖" or (character in "|[]⌊⌋⌈⌉" and total > natural * 1.05):
            total = max(total, natural)
            top, bottom, thick = -(axis + total / 2), total / 2 - axis, .055 * size
            if character in "|‖":
                gap = .17 * size
                parts = [("rect", .1 * size + gap * item, top, thick, total) for item in range(1 + (character == "‖"))]
                return Box((.2 * size + thick) + gap * (character == "‖"), -top, bottom, parts)
            arm, left = .24 * size, character in "[⌊⌈"
            x0, x1 = (.12 * size, .12 * size + arm) if left else (.04 * size + arm, .04 * size)
            inner = x0 + (thick if left else -thick)
            points = [(x0, top), (x1, top), (x1, top + thick), (inner, top + thick)] if character not in "⌊⌋" else [(x0, top), (inner, top)]
            points += [(inner, bottom - thick), (x1, bottom - thick), (x1, bottom), (x0, bottom)] if character not in "⌈⌉" else [(inner, bottom), (x0, bottom)]
            return Box(arm + .16 * size, -top, bottom, [_polygon(*points)])
        if total <= natural * 1.05:
            return glyph
        stretch = total / natural
        wide = min(1 + .22 * (stretch - 1), 1.7)
        source = self.glyphs.get(character, "math")
        tall = Box(source.width * size * wide, source.height * size * stretch, source.depth * size * stretch,
                   source.placed(sx=size * wide, sy=size * stretch))
        return self.centred(tall, style)

    def node(self, node: tuple[Any, ...], style: str, font: str | None) -> Box:
        return getattr(self, f"_{node[0]}")(node, style, font)

    def _symbol(self, node, style, font):
        return self.symbol(node[1], node[3], font).scaled(SIZES[style])

    def _group(self, node, style, font):
        return self.row(node[1], style, font)

    def _font(self, node, style, font):
        return self.row(node[2], style, node[1])

    def _text(self, node, style, font):
        return self.paragraph_line(node[1], node[2], style)

    def _function(self, node, style, font):
        return self.words(node[1], "rm").scaled(SIZES[style])

    def _large(self, node, style, font):
        return self.centred(self.glyphs.get(node[1], "math").scaled(SIZES[style] * (node[2] if style == "D" else 1)), style)

    def _phantom(self, node, style, font):
        if node[1] is None:
            return Box()
        inner = self.row(node[1], style, font) if isinstance(node[1], list) else self.node(node[1], style, font)
        width = inner.width if isinstance(node[1], list) else 0
        return Box(width, inner.height, inner.depth, [], inner.italic, inner.character)

    def _scripts(self, node, style, font):
        _, base, above, below, primes = node
        size, small = SIZES[style], SMALLER[style]
        nucleus = self.node(base, style, font)
        if primes:  # The font already draws them raised.
            mark = self.glyphs.get("′", "math").scaled(size)
            lift = 0.0 if nucleus.character else max(0.0, nucleus.height - mark.height)
            marked = Box(nucleus.width + nucleus.italic, nucleus.height, nucleus.depth, nucleus.placed(), 0, nucleus.character)
            for _ in range(primes):
                marked.parts += mark.placed(marked.width, -lift)
                marked.width += mark.width
            nucleus = marked
        upper = self.row(above, small, font) if above else None
        lower = self.row(below, small, font) if below else None
        if style == "D" and ((base[0] == "large" and base[3]) or (base[0] == "function" and base[2])
                             or (base[0] in {"overbrace", "underbrace"})):
            return self.stacked(nucleus, upper, lower, size)
        x_height = self.glyphs.x_height * size
        small_size = SIZES[small]
        up = max(0 if nucleus.character else nucleus.height - .386 * small_size, (.413 if style == "D" else .363) * size)
        down = max(0 if nucleus.character else nucleus.depth + .05 * small_size, (.247 if upper else .15) * size)
        if upper:
            up = max(up, upper.depth + x_height / 4)
        if lower:
            down = max(down, lower.height - .8 * x_height)
        if upper and lower and (gap := (up - upper.depth) - (lower.height - down)) < 4 * RULE * size:
            down += 4 * RULE * size - gap
        slanted = base[0] == "large" and not base[3]  # Limits of an integral follow its slope.
        lean = nucleus.italic + (.04 * size if nucleus.character else 0)
        result = Box(nucleus.width, nucleus.height, nucleus.depth, nucleus.placed())
        end = nucleus.width
        if upper:
            x = nucleus.width + (.06 * size if slanted else lean)
            result.parts += upper.placed(x, -up)
            result.height, end = max(result.height, up + upper.height), max(end, x + upper.width)
        if lower:
            x = nucleus.width - (.28 * size if slanted else 0)
            result.parts += lower.placed(x, down)
            result.depth, end = max(result.depth, down + lower.depth), max(end, x + lower.width)
        result.width = end + .05 * size
        return result

    def stacked(self, middle: Box, upper: Box | None, lower: Box | None, size: float) -> Box:
        width = max(box.width for box in (middle, upper, lower) if box)
        result = Box(width, middle.height, middle.depth, middle.placed((width - middle.width) / 2))
        if upper:
            y = middle.height + .14 * size + upper.depth
            result.parts += upper.placed((width - upper.width) / 2, -y)
            result.height = y + upper.height
        if lower:
            y = middle.depth + max(.14 * size, .5 * size - lower.height) + lower.height
            result.parts += lower.placed((width - lower.width) / 2, y)
            result.depth = y + lower.depth
        return result

    def _fraction(self, node, style, font):
        _, name, above, below = node
        style = {"dfrac": "D", "tfrac": "T"}.get(name, style)
        size, inner = SIZES[style], {"D": "T", "T": "S"}.get(style, "SS")
        upper, lower = self.row(above, inner, font), self.row(below, inner, font)
        rule = 0 if name == "binom" else RULE * size
        gap = (3 if style == "D" else 1.4) * RULE * size
        if name == "binom":
            gap = (3.5 if style == "D" else 1.5) * RULE * size
        axis = self.glyphs.axis * size
        up = max((.677 if style == "D" else .394) * size, axis + rule / 2 + gap + upper.depth)
        down = max((.686 if style == "D" else .345) * size, lower.height + gap + rule / 2 - axis)
        inside = max(upper.width, lower.width)
        side = .12 * size
        width = inside + 2 * side
        parts = upper.placed(side + (inside - upper.width) / 2, -up)
        if rule:
            parts.append(("rect", side, -(axis + rule / 2), inside, rule))
        parts += lower.placed(side + (inside - lower.width) / 2, down)
        box = Box(width, up + upper.height, down + lower.depth, parts)
        return self.fenced("(", box, ")", style) if name == "binom" else box

    def fenced(self, left: str, body: Box, right: str, style: str) -> Box:
        axis = self.glyphs.axis * SIZES[style]
        extent = max(body.height - axis, body.depth + axis)
        return _beside([self.fence(left, extent, style), body, self.fence(right, extent, style)])

    def _fence(self, node, style, font):
        return self.fenced(node[1], self.row(node[2], style, font), node[3], style)

    def _big(self, node, style, font):
        return self.fence(node[1], node[2] / 2, style)

    def _root(self, node, style, font):
        _, index, body = node
        size = SIZES[style]
        inner, rule = self.row(body, style, font), RULE * size
        gap = rule + (.25 * self.glyphs.x_height * size if style == "D" else rule * .25)
        height = max(inner.height, self.glyphs.x_height * size * 1.3)
        top, bottom = -(height + gap + rule), inner.depth + .04 * size
        total = bottom - top
        hook = bottom - min(.46 * total, .5 * size)
        sign = .62 * size + min(.05 * total, .12 * size)

        def at(x: float, y: float) -> tuple[float, float]:
            return x * size, y
        points = [at(.02, hook + .04 * size), at(.17, hook - .07 * size), at(.375, bottom - .17 * size), (sign - .035 * size, top),
                  (sign, top), (sign, top + rule), at(.40, bottom), at(.345, bottom), at(.125, hook + .005 * size), at(.045, hook + .065 * size)]
        parts, start = [], 0.0
        if index is not None:
            degree = self.row(index, "SS", font)
            start = max(0, degree.width - .22 * size)
            parts += degree.placed(max(0, .22 * size - degree.width), hook - .12 * size - degree.depth)
        parts += Box(parts=[_polygon(*points), ("rect", sign - .01 * size, top, inner.width + .05 * size, rule)]).placed(start)
        parts += inner.placed(start + sign)
        return Box(start + sign + inner.width + .06 * size, -top + rule, bottom, parts)

    def _accent(self, node, style, font):
        _, name, body = node
        inner, size = self.row(body, style, font), SIZES[style]
        middle = inner.width / 2 + inner.italic * .5 + (.05 * size if inner.character else 0)
        base = -(inner.height + .1 * size)
        if name == "bar":
            width = max(inner.width * .85, .3 * size) if inner.character else inner.width
            mark: list[tuple[Any, ...]] = [("rect", middle - width / 2, base - RULE * size, width, RULE * size)]
        elif name in {"dot", "ddot"}:
            dot = self.glyphs.get(".", "rm")
            shifts = (0,) if name == "dot" else (-.13, .13)
            mark = [part for shift in shifts for part in dot.placed(middle + (shift - dot.width / 2) * size, base, size)]
        elif name == "hat":
            half, tall, thick = .19 * size, .15 * size, .05 * size
            mark = [_polygon((middle - half, base), (middle, base - tall), (middle + half, base), (middle + half - thick * .6, base + thick * .3),
                             (middle, base - tall + thick * 1.5), (middle - half + thick * .6, base + thick * .3))]
        elif name == "tilde":
            glyph = self.glyphs.get("∼", "math").scaled(.6 * size)
            mark = glyph.placed(middle - glyph.width / 2, base + glyph.height - .14 * size - glyph.depth)
        else:
            half, thick, head = max(.24 * size, min(inner.width * .45, .6 * size)), .042 * size, .1 * size
            y = base - .07 * size
            mark = [_polygon((middle - half, y - thick / 2), (middle + half - head, y - thick / 2), (middle + half - head * 1.5, y - head),
                             (middle + half, y), (middle + half - head * 1.5, y + head), (middle + half - head, y + thick / 2), (middle - half, y + thick / 2))]
        return Box(inner.width, inner.height + .3 * size, inner.depth, [*inner.placed(), *mark], inner.italic, inner.character)

    def _overline(self, node, style, font):
        inner, rule = self.row(node[1], style, font), RULE * SIZES[style]
        return Box(inner.width, inner.height + 5 * rule, inner.depth,
                   [*inner.placed(), ("rect", 0, -(inner.height + 4 * rule), inner.width, rule)])

    def _underline(self, node, style, font):
        inner, rule = self.row(node[1], style, font), RULE * SIZES[style]
        return Box(inner.width, inner.height, inner.depth + 5 * rule,
                   [*inner.placed(), ("rect", 0, inner.depth + 3 * rule, inner.width, rule)])

    def brace(self, width: float, size: float) -> Box:
        """A horizontal brace whose tip points down, drawn below y = 0."""
        width, tall, thick = max(width, .6 * size), .3 * size, .06 * size
        half, bend = width / 2, min(.22 * size, width / 5)
        top, middle, bottom = 0.0, tall / 2, tall

        def side(sign: int, offset: float) -> list[tuple[Any, ...]]:
            y = middle + offset
            return [("C", half + sign * (half - bend * .15), top + (y - top) * .9, half + sign * (half - bend * .5), y, half + sign * (half - bend), y),
                    ("L", half + sign * bend, y), ("C", half + sign * bend * .5, y, half + sign * bend * .12, y + (bottom - y) * .3, half, bottom)]
        outline: list[tuple[Any, ...]] = [("M", 0.0, top), *side(-1, thick / 2)]
        for sign, offset in ((1, thick / 2), ):
            curve = side(sign, offset)
            outline += [("C", *curve[2][3:5], *curve[2][1:3], half + bend, middle + offset), ("L", width - bend, middle + offset),
                        ("C", *curve[0][3:5], *curve[0][1:3], width, top)]
        upper = side(1, -thick / 2)
        outline += [upper[0], upper[1], ("C", *upper[2][1:5], half, bottom - thick * 1.6)]
        left = side(-1, -thick / 2)
        outline += [("C", *left[2][3:5], *left[2][1:3], half - bend, middle - thick / 2), ("L", bend, middle - thick / 2),
                    ("C", *left[0][3:5], *left[0][1:3], 0.0, top), ("Z",)]
        return Box(width, 0, tall, [("path", tuple(outline), (1.0, 1.0, 0.0, 0.0))])

    def _underbrace(self, node, style, font):
        inner, size = self.row(node[1], style, font), SIZES[style]
        brace = self.brace(inner.width, size)
        width, y = max(brace.width, inner.width), inner.depth + .1 * size
        return Box(width, inner.height, y + brace.depth, [*inner.placed((width - inner.width) / 2), *brace.placed((width - brace.width) / 2, y)])

    def _overbrace(self, node, style, font):
        inner, size = self.row(node[1], style, font), SIZES[style]
        brace = self.brace(inner.width, size)
        width, y = max(brace.width, inner.width), inner.height + .1 * size
        return Box(width, y + brace.depth, inner.depth, [*inner.placed((width - inner.width) / 2), *brace.placed((width - brace.width) / 2, -y, 1, -1)])

    def _boxed(self, node, style, font):
        inner, size = self.row(node[1], style, font), SIZES[style]
        pad, rule = .3 * size, RULE * size
        width, top, tall = inner.width + 2 * pad, -(inner.height + pad), inner.height + inner.depth + 2 * pad
        return Box(width, -top, inner.depth + pad, [
            ("rect", 0, top, width, rule), ("rect", 0, top + tall - rule, width, rule), ("rect", 0, top, rule, tall),
            ("rect", width - rule, top, rule, tall), *inner.placed(pad)])

    def _table(self, node, style, font):
        _, kind, left, rows, right = node
        size, inner = SIZES[style], "T" if style in {"D", "T"} else style
        cells = [[self.row(cell, inner, font) for cell in line] for line in rows]
        columns = max((len(line) for line in cells), default=0)
        widths = [max((line[item].width for line in cells if item < len(line)), default=0) for item in range(columns)]
        gap, unit = (.28 if kind == "aligned" else 1.0) * size, 1.2045 * size  # 12 pt lines at 10 pt.
        heights = [max([.7 * unit, *(cell.height + .05 * size for cell in line)]) for line in cells]
        depths = [max([.3 * unit, *(cell.depth + .05 * size for cell in line)]) for line in cells]
        total = sum(heights) + sum(depths)
        y, parts = -(total / 2 + self.glyphs.axis * size), []
        top = y
        for line, height, depth in zip(cells, heights, depths, strict=True):
            y += height
            x = 0.0
            for item, cell in enumerate(line):
                align = {"aligned": 1.0 - item % 2, "cases": 0.0}.get(kind, .5)
                parts += cell.placed(x + (widths[item] - cell.width) * align, y)
                x += widths[item] + gap
            y += depth
        body = Box(sum(widths) + gap * max(columns - 1, 0), -top, y, parts)
        return body if not left and not right and kind != "array" else self.fenced(left, body, right, style)

    # Text mode --------------------------------------------------------------------------------------------------------
    def paragraph_line(self, source: str, variant: str = "rm", style: str = "T") -> Box:
        """A line of words, with formulas between dollar signs."""
        boxes, reader, size = [], Reader(source), SIZES[style]
        while (token := reader.peek()) is not None:
            reader.take()
            name = token[1:]
            if marker := Reader.marker(token):
                boxes.append(Box(parts=[marker]))
            elif token.isspace() or token in {"~", "\\ "}:
                boxes.append(Box(.25 * size))
            elif token == "$":
                boxes.append(self.row(reader.row({"$"}), "T" if style == "D" else style))
            elif token in {"{", "}"}:
                continue
            elif not token.startswith("\\"):
                character = {"`": "‘", "'": "’"}.get(token, token)
                if token in "`'" and reader.peek() == token:
                    reader.take()
                    character = {"`": "“", "'": "”"}[token]
                elif token == "-" and reader.peek() == "-":
                    reader.take()
                    character = "–"
                    if reader.peek() == "-":
                        reader.take()
                        character = "—"
                boxes.append(self.glyphs.get(character, variant).scaled(size))
            elif name in _TEXT_FONTS:
                boxes.append(self.paragraph_line(reader.raw(), _TEXT_FONTS[name], style))
            elif name in _TEXT_ESCAPES:
                boxes.append(self.glyphs.get(_TEXT_ESCAPES[name], variant).scaled(size))
                if reader.peek() is not None and reader.peek().isspace():
                    reader.take()
            elif token in {"\\,", "\\;", "\\:"}:
                boxes.append(Box(_SPACES[token] / 18 * size))
            elif len(name) == 1 and not name.isalnum() and name != "\\":
                boxes.append(self.glyphs.get(name, variant).scaled(size))
            elif name in {"centering", "noindent", "normalfont"}:
                continue
            else:
                raise FormulaUnsupported(f"{token} needs LaTeX.")
        return _beside(boxes)

    def paragraph(self, source: str) -> Box:
        lines = [self.paragraph_line(line) for line in re.split(r"\\\\", source)]
        width, result = max(line.width for line in lines), Box()
        for index, line in enumerate(lines):
            y = index * 1.2045
            if result.parts:
                y = max(y, result.depth + line.height + .1)
            result.parts += line.placed((width - line.width) / 2, y)
            result.height = max(result.height, line.height - y)
            result.depth = max(result.depth, y + line.depth)
        result.width = width
        return result


def _number(value: float) -> str:
    return f"{value * EM:.5f}".rstrip("0").rstrip(".") or "0"


def _svg(box: Box) -> str:
    body = []
    for part in box.parts:
        if part[0] == "open":
            body.append(f"<g id='{part[1]}'>")
        elif part[0] == "close":
            body.append("</g>")
        elif part[0] == "rect":
            x, y, width, height = map(_number, part[1:])
            body.append(f"<rect x='{x}' y='{y}' width='{width}' height='{height}'/>")
        else:
            _, data, (a, d, e, f) = part
            commands = "".join(
                command + " ".join(_number(value * (a, d)[index % 2] + (e, f)[index % 2]) for index, value in enumerate(values))
                for command, *values in data)
            body.append(f"<path d='{commands}'/>")
    margin = .5
    x, y = -margin, -(box.height + margin)
    width, height = box.width + 2 * margin, box.height + box.depth + 2 * margin
    size = " ".join(map(_number, (x, y, width, height)))
    return (f"<?xml version='1.0' encoding='UTF-8'?>\n<!-- {VERSION} -->\n<svg version='1.1' xmlns='http://www.w3.org/2000/svg' "
            f"width='{_number(width)}pt' height='{_number(height)}pt' viewBox='{size}'>\n<g id='page1'>\n" + "\n".join(body) + "\n</g>\n</svg>\n")


_typesetter: Typesetter | None = None


def installed_fonts() -> tuple[str, str]:
    """The first math font and text font of the lists above that this computer has."""
    import manimpango
    available = set(manimpango.list_fonts())
    math = next((name for name in MATH_FONTS if name in available), MATH_FONTS[-1])
    return math, next((name for name in TEXT_FONTS if name in available), TEXT_FONTS[-1])


def typeset(expression: str, environment: str | None) -> str:
    """The SVG for a TeX expression in one of the environments Manim uses: align* for math, center or none for text."""
    global _typesetter
    if _typesetter is None:
        _typesetter = Typesetter(Glyphs(*installed_fonts()))
    if environment in {None, "center"}:
        return _svg(_typesetter.paragraph(expression))
    if environment not in {"align*", "equation*", "gather*"}:
        raise FormulaUnsupported(f"The {environment} environment needs LaTeX.")
    reader = Reader(expression)
    rows = []
    while reader.peek() is not None or not rows:
        rows.append(reader.row({"\\\\", None}))
    if len(rows) == 1:
        return _svg(_typesetter.row(rows[0], "D"))
    lines = [_typesetter.row(row, "D") for row in rows]
    result, width = Box(), max(line.width for line in lines)
    for line in lines:
        y = result.depth + line.height + (.4 if result.parts else 0)
        y = y if result.parts else 0
        result.parts += line.placed(width - line.width, y)
        result.height, result.depth = max(result.height, line.height - y), y + line.depth
    result.width = width
    return _svg(result)


def svg_file(expression: str, environment: str | None, folder: Path) -> Path:
    """Named after its content, so a formula is typeset once per folder."""
    name = hashlib.sha256(f"{VERSION}\0{environment}\0{expression}".encode()).hexdigest()[:16]
    path = folder / f"{name}.svg"
    if not path.exists():
        text = typeset(expression, environment)
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return path
