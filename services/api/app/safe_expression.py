"""The restricted expression grammar shared by the renderer and verifier."""
from __future__ import annotations

import ast
import math


SAFE_FUNCTIONS = {"sin", "cos", "tan", "exp", "log", "sqrt", "abs"}
_SYNTAX = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow,
           ast.Mod, ast.USub, ast.UAdd, ast.Name, ast.Load, ast.Constant, ast.Call)


class InvalidExpression(ValueError):
    pass


def finite_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def parse_expression(source: str, variables: set[str]) -> ast.Expression:
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, RecursionError) as error:
        names = ", ".join(sorted(variables))
        raise InvalidExpression(f"Use a valid expression with the supported variables ({names}).") from error
    nodes = list(ast.walk(tree))
    if len(nodes) > 80:
        raise InvalidExpression("Expression is too complex; keep it under 80 syntax nodes.")
    function_names = {id(node.func) for node in nodes if isinstance(node, ast.Call)}
    for node in nodes:
        if not isinstance(node, _SYNTAX):
            raise InvalidExpression(f"Expression contains unsupported syntax: {type(node).__name__}.")
        if isinstance(node, ast.Name) and node.id not in variables and (id(node) not in function_names or node.id not in SAFE_FUNCTIONS):
            raise InvalidExpression(f"Expression name '{node.id}' is not supported.")
        if isinstance(node, ast.Constant) and not finite_number(node.value):
            raise InvalidExpression("Use finite numeric constants in function expressions.")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_FUNCTIONS:
                raise InvalidExpression("Only sin, cos, tan, exp, log, sqrt, and abs function calls are supported.")
            if node.keywords or len(node.args) != 1:
                raise InvalidExpression("Function expressions take exactly one positional argument.")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            exponent = node.right
            if isinstance(exponent, ast.UnaryOp) and isinstance(exponent.op, (ast.USub, ast.UAdd)):
                exponent = exponent.operand
            if not isinstance(exponent, ast.Constant) or not finite_number(exponent.value) or abs(exponent.value) > 12:
                raise InvalidExpression("Use a numeric exponent between -12 and 12.")
    return tree
