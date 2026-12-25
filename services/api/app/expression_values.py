"""Values of the author's expressions for Fast geometry. Only expressions that pass the safe parser are worked out."""
from __future__ import annotations

import ast
import cmath
import math
from functools import lru_cache

from .verification.safe_expression import parse_expression as _validate_expression

_FUNCTIONS = {name: getattr(math, name) for name in ("sin", "cos", "tan", "exp", "log", "sqrt")}
_FUNCTIONS["abs"] = abs
_COMPLEX_FUNCTIONS = {name: getattr(cmath, name) for name in ("sin", "cos", "tan", "exp", "log", "sqrt")}
_COMPLEX_FUNCTIONS["abs"] = abs


@lru_cache(maxsize=256)
def _parsed_expression(source: str, variables: frozenset[str]) -> ast.Expression:
    # Private to this evaluator: we only read the returned AST, never rewrite or expose it.
    return _validate_expression(source, set(variables))


def parse_expression(source: str, variables: set[str]) -> ast.Expression:
    # Do not retain unbounded source text (e.g. long whitespace around a small valid AST).
    if len(source) > 1024:
        return _validate_expression(source, variables)
    return _parsed_expression(source, frozenset(variables))


def expression_value(tree: ast.Expression, values: dict[str, float]) -> float:
    def value(node: ast.expr) -> float:
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.UnaryOp):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.Call):
            return _FUNCTIONS[node.func.id](value(node.args[0]))
        left, right = value(node.left), value(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Mod):
            return left % right
        return left ** right

    result = value(tree.body)
    if not isinstance(result, (int, float)) or not math.isfinite(result) or abs(result) > 10**6:
        raise ValueError("The expression exceeds approximate preview's finite coordinate range.")
    return float(result)


def bounded_value(tree: ast.Expression, values: dict[str, float]) -> float:
    try:
        result = expression_value(tree, values)
    except (ValueError, ArithmeticError):
        return 0.0
    return max(-100.0, min(100.0, result))


def complex_value(tree: ast.Expression, z: complex) -> complex:
    def value(node: ast.expr) -> complex:
        if isinstance(node, ast.Constant):
            return complex(node.value)
        if isinstance(node, ast.Name):
            if node.id == "z":
                return z
            raise ValueError(f"Unsupported variable '{node.id}' in complex function.")
        if isinstance(node, ast.UnaryOp):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.Call):
            fn = _COMPLEX_FUNCTIONS[node.func.id]
            return complex(fn(value(node.args[0])))
        left, right = value(node.left), value(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        return left ** right

    result = value(tree.body)
    if not (math.isfinite(result.real) and math.isfinite(result.imag)) or abs(result) > 10**6:
        raise ValueError("Complex expression exceeds approximate preview's finite coordinate range.")
    return result
