"""Reads a formula the way people write it (2x, x^2, sin x, |x|) and spells it for the restricted grammar.

Nothing is evaluated here, and what comes out still has to pass `parse_expression`. A formula that the restricted
grammar already accepts is returned unchanged, so a saved scene keeps its generated code. Where people read the same
text in two ways (1/2x), the author is asked for brackets. `apps/web/src/live/expression.ts` reads the same language;
`tests/written_formulas.json` keeps the two in step.
"""
from __future__ import annotations

import ast
import math
import re
from collections.abc import Collection
from functools import cache, lru_cache

from .safe_expression import SAFE_FUNCTIONS, InvalidExpression, parse_expression

MAX_LENGTH = 200
_MAX_DEPTH = 16
_CONSTANTS = {"pi": math.pi, "e": math.e}
# Functions the grammar does not have, in terms of those it does have.
_LOG_BASES = {"log10": 10, "log2": 2}
_RECIPROCALS = {"sec": "cos", "csc": "sin"}
_FUNCTIONS = frozenset({*SAFE_FUNCTIONS, "ln", "cot", *_LOG_BASES, *_RECIPROCALS})
# Names people know from elsewhere. Without this list `asin(a)` could be read as a*sin(a).
_UNAVAILABLE = frozenset({f"{arc}{name}{h}" for arc in ("", "a", "arc", "ar") for name in ("sin", "cos", "tan", "sec", "csc", "cot") for h in ("", "h")}
                         - _FUNCTIONS | {"floor", "ceil", "round", "min", "max", "sign", "sgn", "mod", "root", "cbrt"})
_MAX_NODES = 80
_SPELLINGS = str.maketrans({"·": "*", "×": "*", "⋅": "*", "∙": "*", "÷": "/", "−": "-", "–": "-", "π": " pi ", "θ": " theta ",
                            "[": "(", "]": ")", "{": "(", "}": ")"})
_RAISED = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*(?:e[-+]?\d+)?|\.\d+(?:e[-+]?\d+)?)|([a-z]\w*)|(⁻?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)|(\*\*|[-+*/%^()|√]))", re.IGNORECASE | re.ASCII)
_UNCLEAR_DIVISION = "It is not clear what is divided. Add brackets, for example 1/(2x) or (1/2)x."
_UNCLEAR_POWER = "It is not clear what belongs to the power. Add brackets, for example e^(2x)."
_POWER = "The power must be a number, as in x^3, or the base must be one, as in 2^x."


def _unclear_argument(name: str) -> str:
    return f"Add brackets to show what {name} is taken of, for example {name}(2x)."


def _call(name: str, argument: ast.expr) -> ast.expr:
    if name in _LOG_BASES:
        return ast.BinOp(_call("log", argument), ast.Div(), _call("log", ast.Constant(_LOG_BASES[name])))
    if name in _RECIPROCALS:
        return ast.BinOp(ast.Constant(1), ast.Div(), _call(_RECIPROCALS[name], argument))
    if name == "cot":
        return ast.BinOp(_call("cos", argument), ast.Div(), _call("sin", argument))
    return ast.Call(ast.Name("log" if name == "ln" else name, ast.Load()), [argument], [])


def _constant(node: ast.expr) -> float | None:
    """The value of plain arithmetic on numbers, or None."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp):
        value = _constant(node.operand)
        return None if value is None else -value
    if not isinstance(node, ast.BinOp):
        return None
    left, right = _constant(node.left), _constant(node.right)
    if left is None or right is None:
        return None
    try:
        if isinstance(node.op, ast.Pow):
            value = float(left) ** float(right)
        else:
            value = {ast.Add: lambda: left + right, ast.Sub: lambda: left - right, ast.Mult: lambda: left * right,
                     ast.Div: lambda: left / right, ast.Mod: lambda: left % right}[type(node.op)]()
        return value if isinstance(value, (int, float)) and math.isfinite(value) else None
    except ArithmeticError:
        return None


def _number(value: float) -> ast.expr:
    whole = int(value) if float(value).is_integer() and abs(value) < 1e15 else value
    return ast.UnaryOp(ast.USub(), ast.Constant(-whole)) if whole < 0 else ast.Constant(whole)


def _power(base: ast.expr, exponent: ast.expr) -> ast.expr:
    fixed = _constant(exponent)
    if fixed is not None:
        return ast.BinOp(base, ast.Pow(), _number(fixed))
    # A power that changes: 2^x is exp(x*log(2)), which is the same for every base above zero.
    value = _constant(base)
    if value is None or value <= 0:
        raise InvalidExpression(_POWER)
    return _call("exp", exponent if value == math.e else ast.BinOp(exponent, ast.Mult(), _call("log", base)))


class _Reader:
    def __init__(self, source: str, variables: Collection[str]) -> None:
        self.variables = variables
        self.tokens = self._tokens(source)
        self.index = 0
        self.depth = 0
        self.bars = 0

    def _tokens(self, text: str) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        at, text = 0, text.rstrip()
        while at < len(text):
            match = _TOKEN.match(text, at)
            if match is None:
                character = text[at:].lstrip()[0]
                raise InvalidExpression("Write decimals with a point, for example 0.5." if character == ","
                                        else f"'{character}' cannot be used in a formula.")
            number, word, raised, symbol = match.groups()
            if number:
                found.append(("number", number))
            elif word:
                found.extend(self._words(word))
            elif raised:
                found.extend([("symbol", "^"), ("raised", raised.translate(_RAISED))])
            else:
                found.append(("symbol", "^" if symbol == "**" else symbol))
            at = match.end()
        return found

    def _words(self, word: str) -> list[tuple[str, str]]:
        """One name, or several written together: xy, 2pix, xsin(x)."""
        def kind(name: str) -> str | None:
            if name in self.variables:
                return "variable"
            return "function" if name in _FUNCTIONS else "constant" if name in _CONSTANTS else None

        @cache
        def split(rest: str) -> list[tuple[str, str]] | None:
            for end in range(len(rest), 0, -1):
                name = rest[:end] if rest[:end] in self.variables else rest[:end].lower()
                if (found := kind(name)) is None:
                    if name in _UNAVAILABLE:
                        raise InvalidExpression(f"{name} is not available in formulas.")
                    continue
                if end == len(rest):
                    return [(found, name)]
                # Only letters are taken apart: x2 could be x*2 or x^2.
                if rest.isalpha() and (tail := split(rest[end:])) is not None:
                    return [(found, name), *tail]
            return None

        if (parts := split(word)) is not None:
            return parts
        letters = word.rstrip("0123456789")
        if letters != word and letters.isalpha() and split(letters) is not None:
            digits = word[len(letters):]
            raise InvalidExpression(f"Write {word} as {letters}*{digits} or {letters}^{digits}.")
        names = ", ".join(sorted(self.variables))
        raise InvalidExpression(f"'{word}' is not known here. Use {names}, numbers, pi, e and functions such as sin, sqrt or ln.")

    @property
    def next(self) -> tuple[str, str]:
        return self.tokens[self.index] if self.index < len(self.tokens) else ("end", "")

    def take(self, symbol: str) -> bool:
        if self.next != ("symbol", symbol):
            return False
        self.index += 1
        return True

    def starts_value(self) -> bool:
        kind, text = self.next
        return kind in {"number", "variable", "constant", "function"} or kind == "symbol" and (
            text in "(√" or text == "|" and not self.bars)

    def read(self) -> ast.expr:
        if not self.tokens:
            raise InvalidExpression("Write a formula, for example x^2.")
        result = self.sum()
        if self.next[0] != "end":
            raise InvalidExpression("A bracket is closed that was never opened." if self.next[1] == ")"
                                    else f"The formula cannot be read from '{self.next[1]}' on.")
        return result

    def sum(self) -> ast.expr:
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            raise InvalidExpression("The formula has too many brackets inside each other.")
        left = self.product()
        while self.next in {("symbol", "+"), ("symbol", "-")}:
            operator = ast.Add() if self.next[1] == "+" else ast.Sub()
            self.index += 1
            left = ast.BinOp(left, operator, self.product())
        self.depth -= 1
        return left

    def product(self) -> ast.expr:
        left, divided = self.signed(), False
        while True:
            if self.next in {("symbol", "*"), ("symbol", "/"), ("symbol", "%")}:
                symbol = self.next[1]
                self.index += 1
                left = ast.BinOp(left, {"*": ast.Mult, "/": ast.Div, "%": ast.Mod}[symbol](), self.signed())
                divided = symbol != "*"
            elif self.starts_value():
                if self.next[0] == "number":
                    raise InvalidExpression(f"Put a sign such as * or + before {self.next[1]}.")
                if divided:
                    raise InvalidExpression(_UNCLEAR_DIVISION)
                left = ast.BinOp(left, ast.Mult(), self.signed())
            else:
                return left

    def signed(self) -> ast.expr:
        minus = False
        while self.next in {("symbol", "+"), ("symbol", "-")}:
            minus ^= self.next[1] == "-"
            self.index += 1
        value = self.power()
        return ast.UnaryOp(ast.USub(), value) if minus else value

    def power(self) -> ast.expr:
        base = self.value()
        if not self.take("^"):
            return base
        simple = self.next[0] in {"number", "variable", "constant"} or self.next[1] in {"+", "-"}
        exponent = self.exponent()
        # In e^2x the x may belong to the power; in x^2y nobody reads it so.
        if simple and _constant(base) is not None and self.starts_value() and (
                self.next[0] in {"variable", "constant"} or _constant(exponent) is not None and self.next[0] != "function"):
            raise InvalidExpression(_UNCLEAR_POWER)
        return _power(base, exponent)

    def exponent(self) -> ast.expr:
        if self.next[0] == "raised":
            self.index += 1
            return _number(int(self.tokens[self.index - 1][1]))
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            raise InvalidExpression("The formula has too many powers inside each other.")
        value = self.signed()
        self.depth -= 1
        return value

    def group(self, close: str) -> ast.expr:
        bars, self.bars = self.bars, int(close == "|")
        value = self.sum()
        if not self.take(close):
            raise InvalidExpression("A bracket is not closed." if close == ")" else "Write absolute values between two bars, for example |x|.")
        self.bars = bars
        return value

    def value(self) -> ast.expr:
        kind, text = self.next
        self.index += 1
        if kind == "number":
            return ast.Constant(float(text) if set(text.lower()) & set(".e") else int(text))
        if kind == "variable":
            return ast.Name(text, ast.Load())
        if kind == "constant":
            return ast.Constant(_CONSTANTS[text])
        if kind == "function":
            return self.function(text)
        if text == "(":
            return self.group(")")
        if text == "|":
            return _call("abs", self.group("|"))
        if text == "√":
            if self.take("("):
                return _call("sqrt", self.group(")"))
            if self.next[0] not in {"number", "variable", "constant"}:
                raise InvalidExpression("Add brackets after √, for example √(2x).")
            root = _call("sqrt", self.value())
            if self.next == ("symbol", "^") or self.starts_value() and self.next[0] != "function":
                raise InvalidExpression("Add brackets after √, for example √(2x).")
            return root
        raise InvalidExpression("The formula is not finished." if kind == "end" else f"Something is missing before '{text}'.")

    def function(self, name: str) -> ast.expr:
        power = None
        if self.take("^"):
            kind, text = self.next
            power = int(text) if kind in {"number", "raised"} and text.isdigit() else None
            if not power:
                raise InvalidExpression(f"Write a power of {name} as {name}(x)^2. Inverse functions such as arc{name} are not available.")
            self.index += 1
        if self.take("("):
            argument = self.group(")")
        elif self.take("|"):
            argument = _call("abs", self.group("|"))
        else:
            argument = self.bare_argument(name)
        value = _call(name, argument)
        return value if power is None else ast.BinOp(value, ast.Pow(), ast.Constant(power))

    def bare_argument(self, name: str) -> ast.expr:
        """What sin x, sin 2x and sin x^2 are taken of. Everything less obvious needs brackets."""
        if self.next[0] not in {"number", "variable", "constant"}:
            raise InvalidExpression(_unclear_argument(name))
        argument = self.power()
        while self.next[0] in {"variable", "constant"}:
            argument = ast.BinOp(argument, ast.Mult(), self.power())
        kind, text = self.next
        if kind == "number" or kind == "symbol" and (text in "/%(√" or text == "|" and not self.bars or text == "*" and _constant(argument) is not None):
            raise InvalidExpression(_unclear_argument(name))
        return argument


def _right_side(source: str, variables: Collection[str]) -> str:
    """The formula itself when it is written with a name for its value: y = x^2, f(x) = x^2."""
    if "=" not in source:
        return source
    left, _, right = source.partition("=")
    name = re.fullmatch(r"\s*(?:|([a-z])'?(?:\s*\(\s*([a-z]+(?:\s*,\s*[a-z]+)*)\s*\))?|dy\s*/\s*dx)\s*", left, re.IGNORECASE)
    named = name is not None and name[1] not in variables and {part.strip() for part in (name[2] or "").split(",")} <= {"", *variables}
    if not named or "=" in right:
        raise InvalidExpression("Write only the formula, without an equals sign. For a curve such as x^2 + y^2 = 4, write x^2 + y^2 - 4."
                                if len(variables) > 1 else "Write only the formula, without an equals sign.")
    return right


@lru_cache(maxsize=512)
def _read(source: str, variables: frozenset[str]) -> str:
    try:
        parse_expression(source, set(variables))
        return source
    except InvalidExpression:
        pass
    if len(source) > MAX_LENGTH:
        raise InvalidExpression(f"Keep the formula under {MAX_LENGTH} characters.")
    tree = _Reader(_right_side(source.translate(_SPELLINGS), variables), variables).read()
    if sum(1 for _ in ast.walk(tree)) > _MAX_NODES * 2:
        raise InvalidExpression("The formula is too long. Split it over two blocks.")
    spelled = ast.unparse(tree)
    parse_expression(spelled, set(variables))
    return spelled


def read_formula(source: str, variables: Collection[str]) -> str:
    """The formula in the restricted grammar. Raises InvalidExpression, in words for the author."""
    if len(source) > 1024:
        raise InvalidExpression(f"Keep the formula under {MAX_LENGTH} characters.")
    return _read(source, frozenset(variables))
