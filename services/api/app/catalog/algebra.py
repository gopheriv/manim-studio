from __future__ import annotations

from math import hypot
from typing import Any

from .builders import _node, _p, _port

_VECTOR = "algebra_vector"
_MATRIX = "algebra_matrix"
_INPUT = _p("color", "#58a6ff")
_RESULT = _p("color", "#f1c27d")
_ACCENT = _p("color", "#91d4bd")
_VECTOR_PARAMETERS = {"coordinates": _p("vector", [2, 1], min_value=-6, max_value=6)}
_MATRIX_PARAMETERS = {"entries": _p("matrix", [[2, 1], [0, 1]], min_rows=2, max_rows=2,
                                  min_cols=2, max_cols=2, min_value=-5, max_value=5)}
_COLOR = {"color": _RESULT}


def _vector(handle: str, label: str) -> dict[str, Any]:
    return _port(handle, label, _VECTOR, required=True)


def _matrix(handle: str, label: str) -> dict[str, Any]:
    return _port(handle, label, _MATRIX, required=True)


_ONE_VECTOR = [_vector("vector", "Vector Coordinates")]
_TWO_VECTORS = [_vector("left", "First Vector"), _vector("right", "Second Vector")]
_ONE_MATRIX = [_matrix("matrix", "2×2 Matrix Value")]
VERIFIABLE_MATRIX_KINDS = {
    "algebra_matrix_product", "algebra_matrix_transpose", "algebra_matrix_inverse",
    "algebra_matrix_determinant", "algebra_matrix_rank", "algebra_transform_vector", "algebra_solve_system",
}


def _operation(name: str, label: str, description: str, inputs: list[dict[str, Any]], tags: list[str],
               subcategory: str, parameters: dict[str, Any] = _COLOR) -> dict[str, Any]:
    return _node(f"algebra.{name}", label, "Algebra", description, f"algebra_{name}", parameters,
                 inputs=inputs, tags=tags, subcategory=subcategory)


ALGEBRA_COMPONENTS = [
    _node("algebra.vector_value", "Vector Coordinates", "Algebra", "Share an ordered pair across vector calculations and diagrams.",
          "algebra_vector_value", _VECTOR_PARAMETERS, outputs=[_port("vector", "Vector · (x, y)", _VECTOR)],
          tags=["vector value", "ordered pair", "coordinates", "linear algebra"], subcategory="Values"),
    _node("algebra.matrix_value", "2×2 Matrix Value", "Algebra", "Share a numerical 2×2 linear map across matrix operations and diagrams.",
          "algebra_matrix_value", _MATRIX_PARAMETERS, outputs=[_port("matrix", "2×2 Matrix", _MATRIX)],
          tags=["matrix value", "linear map", "matrix entries", "linear algebra"], subcategory="Values"),
    _operation("draw_vector", "Draw a Vector", "Draw a connected vector as an arrow from the origin. Use optional axes to set the data scale.",
               [*_ONE_VECTOR, _port("axes", "2D Axes", "mobject", requires_capabilities=["two_dimensional_axes"])],
               ["vector diagram", "vector arrow", "draw vector"], "Vector Diagrams", {"color": _INPUT}),
    _operation("add_vectors", "Add Vectors", "Place the second vector at the first vector's tip and draw the resultant.",
               _TWO_VECTORS, ["vector addition", "head to tail", "resultant"], "Vector Diagrams"),
    _operation("subtract_vectors", "Subtract Vectors", "Draw both vectors from the origin and show the difference from the second tip to the first.",
               _TWO_VECTORS, ["vector subtraction", "difference", "tip to tip"], "Vector Diagrams"),
    _operation("scale_vector", "Scale a Vector", "Compare a vector with its scalar multiple, including direction reversal for negative scalars.",
               _ONE_VECTOR, ["scalar multiple", "stretch vector", "multiply vector"], "Vector Diagrams",
               {"color": _RESULT, "factor": _p("number", 1.5, min=-3, max=3)}),
    _operation("linear_combination", "Linear Combination", "Scale each input by its own coefficient and draw their sum with both contributing arrows.",
               _TWO_VECTORS, ["linear combination", "weighted sum", "coefficients"], "Vector Diagrams",
               {"color": _RESULT, "first_factor": _p("number", 0.75, min=-3, max=3),
                "second_factor": _p("number", 1.25, min=-3, max=3)}),
    _operation("vector_magnitude", "Vector Magnitude", "Label the Euclidean length of the connected vector.",
               _ONE_VECTOR, ["length", "vector norm", "magnitude"], "Vector Diagrams"),
    _operation("normalize_vector", "Normalize a Vector", "Draw the unit vector pointing in the same direction and show its tip on the unit circle.",
               _ONE_VECTOR, ["unit vector", "normalization", "normalize"], "Vector Diagrams"),
    _operation("project_vector", "Project a Vector", "Resolve a vector onto a nonzero direction and show its perpendicular component.",
               [_vector("vector", "Vector to Project"), _vector("direction", "Direction Vector")],
               ["orthogonal projection", "project vector", "rejection", "perpendicular component"], "Vector Diagrams",
               {"color": _RESULT, "show_perpendicular": _p("boolean", True)}),
    _operation("angle_between", "Angle Between Vectors", "Show the smaller angle between two nonzero vectors with an arc and degree label.",
               _TWO_VECTORS, ["vector angle", "angle between", "degrees"], "Vector Diagrams"),
    _operation("dot_product", "Vector Dot Product", "Evaluate the dot product of two connected vectors and show the result beside them.",
               _TWO_VECTORS, ["dot product", "inner product", "scalar product"], "Vector Diagrams"),
    _operation("parallelogram_area", "Parallelogram Area", "Build the parallelogram from two vectors and label its unsigned area.",
               _TWO_VECTORS, ["parallelogram", "area from vectors", "absolute determinant"], "Subspaces"),
    _operation("span", "Span of Two Vectors", "Show whether two vectors span the origin, a line, or the full plane.",
               _TWO_VECTORS, ["vector span", "independence", "subspace", "rank"], "Subspaces"),
    _operation("column_space", "Column Space", "Use the columns of a matrix to show its output subspace and dimension.",
               _ONE_MATRIX, ["column space", "range of a matrix", "image subspace"], "Subspaces"),
    _operation("transform_vector", "Apply Matrix to Vector", "Compare a vector with its image under the connected matrix, using column-vector multiplication.",
               [*_ONE_MATRIX, *_ONE_VECTOR], ["matrix times vector", "matrix vector product", "linear transformation"], "Linear Maps"),
    _operation("unit_square_image", "Image of the Unit Square", "Show the transformed unit square with its corners computed by the connected linear map.",
               _ONE_MATRIX, ["unit square transformation", "shear square", "linear map", "determinant area"], "Linear Maps"),
    _operation("eigenvector_diagram", "Eigenvector Directions", "Show two eigendirections and their eigenvalues for a matrix with distinct real eigenvalues.",
               _ONE_MATRIX, ["eigenvectors", "eigenvalues", "eigendirections"], "Linear Maps"),
    _operation("matrix_product", "Matrix Product", "Multiply two matrices in port order: first matrix times second matrix.",
               [_matrix("left", "First Matrix"), _matrix("right", "Second Matrix")],
               ["multiply matrices", "matrix multiplication", "matrix product"], "Matrix Operations"),
    _operation("matrix_transpose", "Matrix Transpose", "Swap the rows and columns of a connected 2×2 matrix.",
               _ONE_MATRIX, ["transpose matrix", "swap rows columns", "matrix transpose"], "Matrix Operations"),
    _operation("matrix_inverse", "Matrix Inverse", "Compute the inverse of an invertible 2×2 matrix and display its entries.",
               _ONE_MATRIX, ["invert matrix", "inverse", "nonsingular"], "Matrix Operations"),
    _operation("matrix_determinant", "Matrix Determinant", "Display the signed determinant of a connected 2×2 matrix.",
               _ONE_MATRIX, ["determinant", "signed area", "orientation change"], "Matrix Operations"),
    _operation("matrix_rank", "Matrix Rank", "Display how many independent directions survive the connected linear map.",
               _ONE_MATRIX, ["rank", "rank of a matrix", "independent columns"], "Matrix Operations"),
    _operation("solve_system", "Solve a Linear System", "Solve Ax = b for a connected invertible coefficient matrix and right-hand vector.",
               [*_ONE_MATRIX, _vector("rhs", "Right-Hand Side Vector")],
               ["solve system", "simultaneous linear equations", "Ax=b"], "Matrix Operations"),
]

ALGEBRA_MANIM_SYMBOLS = {
    f"algebra.{name}": symbols for name, symbols in {
        "draw_vector": ("Arrow", "Dot"), "add_vectors": ("Arrow", "VGroup"), "subtract_vectors": ("Arrow", "VGroup"),
        "scale_vector": ("Arrow", "VGroup"), "linear_combination": ("Arrow", "VGroup"),
        "vector_magnitude": ("Arrow", "MathTex"), "normalize_vector": ("Arrow", "Circle"),
        "project_vector": ("Arrow", "DashedLine"), "angle_between": ("Arrow", "Arc", "MathTex"),
        "dot_product": ("Arrow", "MathTex"), "parallelogram_area": ("Polygon", "MathTex"),
        "span": ("Arrow", "Line", "Rectangle", "MathTex"), "column_space": ("Arrow", "Line", "Rectangle", "MathTex"),
        "transform_vector": ("Arrow", "VGroup"), "unit_square_image": ("Polygon", "VGroup"),
        "eigenvector_diagram": ("Arrow", "MathTex", "VGroup"), "matrix_product": ("Matrix", "MathTex"),
        "matrix_transpose": ("Matrix", "MathTex"), "matrix_inverse": ("Matrix", "MathTex"),
        "matrix_determinant": ("MathTex",), "matrix_rank": ("MathTex",), "solve_system": ("Matrix", "MathTex"),
    }.items()
}
ALGEBRA_INPUT_KINDS = {item["kind"] for item in ALGEBRA_COMPONENTS if item["inputs"]}


def algebra_input_error(kind: str, sources: dict[str, dict[str, Any]]) -> str | None:
    if kind == "algebra_project_vector" and "direction" in sources and hypot(*sources["direction"]["coordinates"]) < 1e-8:
        return "Connect a nonzero direction vector for projection."
    if kind == "algebra_normalize_vector" and "vector" in sources and hypot(*sources["vector"]["coordinates"]) < 1e-8:
        return "Connect a nonzero vector to compute its unit direction."
    if kind == "algebra_angle_between" and any(hypot(*source["coordinates"]) < 1e-8 for source in sources.values()):
        return "Connect two nonzero vectors to measure their angle."
    if kind in {"algebra_matrix_inverse", "algebra_solve_system", "algebra_eigenvector_diagram"} and "matrix" in sources:
        (a, b), (c, d) = sources["matrix"]["entries"]
        det = a * d - b * c
        if kind == "algebra_eigenvector_diagram":
            if (a + d) ** 2 - 4 * det <= 1e-8:
                return "Choose a matrix with two distinct real eigenvalues."
        elif abs(det) < 1e-8:
            return "Connect an invertible matrix: its determinant must be nonzero."
    return None

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
ALGEBRA_PRESENTATION: dict[str, dict] = {
    "algebra.scale_vector": {"parameters": {"factor": {"label": "Scalar", "help": "Number the vector is multiplied by; negative values reverse it.", "group": "Math"}}},
}
