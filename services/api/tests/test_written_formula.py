"""Formulas as people write them: what is read, what is refused, and that they reach the code, the picture and the proof."""

import json
import math
from pathlib import Path

import numpy
import pytest

from app.compiler import compile_analysis
from app.expression_values import expression_value
from app.ir import migrate_editor_scene
from app.scene_evaluator import evaluate_scene
from app.schemas import NodeGraph, SceneConfig, TimelineEvent
from app.verification.safe_expression import InvalidExpression, parse_expression
from app.verification.written_formula import read_formula

SHARED = json.loads((Path(__file__).parent / "written_formulas.json").read_text(encoding="utf-8"))
VALUES = SHARED["values"]


def value_of(source: str) -> float:
    return expression_value(parse_expression(read_formula(source, set(VALUES)), set(VALUES)), VALUES)


@pytest.mark.parametrize(("source", "expected"), SHARED["cases"], ids=[case[0] or "empty" for case in SHARED["cases"]])
def test_formula_has_the_value_people_expect_or_is_refused(source, expected):
    if expected is None:
        with pytest.raises(InvalidExpression):
            value_of(source)
    else:
        assert math.isclose(value_of(source), expected, rel_tol=1e-9)


@pytest.mark.parametrize("source", SHARED["limits"])
def test_formula_that_cannot_be_proven_or_drawn_is_refused(source):
    with pytest.raises(InvalidExpression):
        value_of(source)


@pytest.mark.parametrize("source", ["x**2", "sin(x)", "2*x + 1", "exp(-x**2)", "x ** 2 ", "+x", "((x))", ".5*x"])
def test_formula_that_was_always_accepted_is_passed_on_unchanged(source):
    """Saved projects keep the same source hash."""
    assert read_formula(source, {"x"}) == source


@pytest.mark.parametrize("source", [
    "(" * 199, "sin " * 49 + "x", "|" * 199, "x^" * 99 + "2", "9" * 199 + "^2x", "x" * 5000,
    "__import__('os')", "x.__class__", "(lambda: x)()", "[x for x in x]", "x\n;x", "x\x00",
])
def test_hostile_or_endless_text_is_refused(source):
    with pytest.raises(InvalidExpression):
        parse_expression(read_formula(source, {"x"}), {"x"})


def compiled(expression: str) -> tuple[str, dict]:
    graph = NodeGraph.model_validate({
        "nodes": [{"id": "plot", "componentId": "geometry.function_graph", "parameters": {"expression": expression, "x_min": -2, "x_max": 2}},
                  {"id": "draw", "componentId": "animation.create"}],
        "edges": [{"id": "e", "source": "plot", "sourceHandle": "object", "target": "draw", "targetHandle": "object"}]})
    analysis = migrate_editor_scene(graph, [TimelineEvent(id="v", nodeId="draw", start=0, duration=1, easing="linear")], SceneConfig())
    result = compile_analysis(analysis)
    assert result.valid, result.issues
    return result.code, evaluate_scene(analysis.ir, 1).model_dump(mode="json", exclude={"ir_digest"})


@pytest.mark.parametrize(("written", "programmed"), [
    ("x^2", "x**2"), ("2x", "2*x"), ("y = 2x^2 - 1", "2*x**2 - 1"), ("3 sin 2x", "3*sin(2*x)"), ("|x|", "abs(x)"),
])
def test_written_formula_draws_the_same_curve_in_code_and_in_the_picture(written, programmed):
    code, picture = compiled(written)
    same_code, same_picture = compiled(programmed)

    def curve(source: str):
        """The function of the compiled scene, which is plain numpy."""
        text = source[source.index("lambda x: "):source.index(", x_range=[-2")]
        return eval(text, {"np": numpy})  # noqa: S307

    at = numpy.linspace(-2, 2, 9)
    assert numpy.allclose(curve(code)(at), curve(same_code)(at))
    assert picture == same_picture


def test_refused_formula_names_the_block_and_says_what_to_write():
    graph = NodeGraph.model_validate({"nodes": [{"id": "plot", "componentId": "geometry.function_graph", "parameters": {"expression": "1/2x"}}], "edges": []})
    issues = migrate_editor_scene(graph, [], SceneConfig()).validation.issues
    assert any(issue.node_id == "plot" and "1/(2x)" in issue.message for issue in issues)


def test_written_formulas_and_pi_are_exact_in_proofs():
    checks = [("derivative", "x^2", "2x"), ("equivalent", "sin(pi)", "0"), ("equivalent", "ln e", "1"), ("equivalent", "2x^2", "3x^2")]
    graph = NodeGraph.model_validate({"edges": [], "nodes": [
        {"id": f"check{index}", "componentId": "control.verify_expression", "parameters": {"operation": operation, "expression": left, "expected": right}}
        for index, (operation, left, right) in enumerate(checks)]})
    findings = compile_analysis(migrate_editor_scene(graph, [], SceneConfig())).math_findings
    assert {item.node_id: item.status for item in findings} == {"check0": "verified", "check1": "verified", "check2": "verified", "check3": "disproved"}
