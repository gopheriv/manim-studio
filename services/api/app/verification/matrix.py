"""Exact checks of the values used by the existing 2D algebra diagrams."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Any

from ..schemas import MathFinding


def _expected_cell(source: str) -> Fraction:
    if not re.fullmatch(r"[+-]?(?:\d{1,12}(?:\.\d{1,12})?|\.\d{1,12})(?:/[+-]?\d{1,12})?", source.strip()):
        raise ValueError("Expected entries must be bounded integers, decimals, or integer fractions.")
    numerator, *denominator = source.strip().split("/")
    return Fraction(numerator) / (Fraction(denominator[0]) if denominator else 1)


def _display(matrix: list[list[Fraction]]) -> str:
    return "[" + ", ".join("[" + ", ".join(str(value) for value in row) + "]" for row in matrix) + "]"


def exact_matrix_rank(entries: list[list[float]]) -> int:
    (a, b), (c, d) = [[Fraction(str(value)) for value in row] for row in entries]
    return 2 if a * d != b * c else int(any((a, b, c, d)))


def matrix_finding(kind: str, input_parameters: dict[str, dict[str, Any]],
                   expected_entries: list[list[str]]) -> MathFinding:
    operation = kind.removeprefix("algebra_")
    assumptions = ["Exact authored decimal values", "2×2 matrices and column vectors in connected port order"]

    def report(status: str, actual: str, expected: str, message: str, witness: str | None = None) -> MathFinding:
        return MathFinding(status=status, property=operation, expression=actual, expected=expected,
                           assumptions=assumptions, method="exact_arithmetic", message=message, counterexample=witness)

    try:
        expected = [[_expected_cell(cell) for cell in row] for row in expected_entries]
        matrices = {handle: [[Fraction(str(cell)) for cell in row] for row in values["entries"]]
                    for handle, values in input_parameters.items() if "entries" in values}
        if operation == "matrix_product":
            left, right = matrices["left"], matrices["right"]
            actual = [[sum(left[row][axis] * right[axis][column] for axis in range(2)) for column in range(2)]
                      for row in range(2)]
        else:
            matrix = matrices["matrix"]
            a, b = matrix[0]
            c, d = matrix[1]
            determinant = a*d - b*c
            if operation == "matrix_transpose":
                actual = [list(column) for column in zip(*matrix, strict=True)]
            elif operation == "matrix_determinant":
                actual = [[determinant]]
            elif operation == "matrix_rank":
                rank = exact_matrix_rank(input_parameters["matrix"]["entries"])
                actual = [[Fraction(rank)]]
            elif operation == "transform_vector":
                x, y = (Fraction(str(value)) for value in input_parameters["vector"]["coordinates"])
                actual = [[a*x + b*y], [c*x + d*y]]
            elif operation in {"matrix_inverse", "solve_system"}:
                if determinant == 0:
                    return report("error", operation, _display(expected), "This operation requires an invertible matrix.")
                if operation == "matrix_inverse":
                    actual = [[d/determinant, -b/determinant], [-c/determinant, a/determinant]]
                else:
                    x, y = (Fraction(str(value)) for value in input_parameters["rhs"]["coordinates"])
                    actual = [[(d*x-b*y)/determinant], [(a*y-c*x)/determinant]]
            else:
                return report("unsupported", operation, _display(expected), "This matrix calculation has no exact verifier.")
        if (len(expected), len(expected[0])) != (len(actual), len(actual[0])):
            return report("disproved", _display(actual), _display(expected),
                          "The expected result has different dimensions from the connected calculation.")
        witness = next((f"Row {row + 1}, column {column + 1}: {value} ≠ {expected[row][column]}"
                        for row, values in enumerate(actual) for column, value in enumerate(values)
                        if value != expected[row][column]), None)
        return report("disproved" if witness else "verified", _display(actual), _display(expected),
                      "An exact entry differs from the expected result." if witness else
                      "Exact arithmetic proves the connected matrix result.", witness)
    except (ValueError, ZeroDivisionError) as error:
        return report("error", operation, str(expected_entries), str(error))
