from __future__ import annotations

import pytest

from app.compiler import compile_analysis
from app.formula_tex import normalize_formula
from app.ir import migrate_editor_scene
from app.schemas import GraphRequest


def compiled(component_id: str, parameters: dict):
    request = GraphRequest.model_validate({
        "graph": {"nodes": [{"id": "math", "componentId": component_id, "parameters": parameters},
                            {"id": "show", "componentId": "animation.write"}],
                  "edges": [{"id": "e", "source": "math", "target": "show"}]},
        "timeline": [{"nodeId": "show", "start": 0, "duration": 1}],
    })
    return compile_analysis(migrate_editor_scene(request.graph, request.timeline, request.scene))


@pytest.mark.parametrize("tex", [
    "f'(x)=2x",
    r"f^{\prime}(1)=\boxed{2}",
    r"\mathrm{slope}=\frac{\Delta y}{\Delta x}",
    r"\lim_{h\to 0}\frac{(1+h)^2-1}{h}=2",
    r"\text{tangent: } y=2x-1",
    r"|x-1|<\delta \implies |f(x)-1|<\varepsilon",
])
def test_standard_notation_is_accepted(tex):
    result = compiled("typography.formula", {"tex": tex})
    assert result.valid, result.issues
    assert repr(tex) in result.code


def test_unicode_math_is_rewritten_as_tex():
    assert normalize_formula("f′(x) = 2x") == "f'(x) = 2x"
    assert normalize_formula("x² − 1 ≤ π") == r"x^{2} - 1 \le \pi"
    assert normalize_formula("θ₁ → ∞") == r"\theta_{1} \to \infty"
    result = compiled("typography.formula", {"tex": "f′(1) = 2 · 1"})
    assert result.valid, result.issues
    assert repr(r"f'(1) = 2 \cdot 1") in result.code


@pytest.mark.parametrize(("component_id", "parameters", "message"), [
    ("typography.formula", {"tex": r"\input{secret}"}, "not supported: input"),
    ("typography.formula", {"tex": r"\frac{1}{2"}, "unbalanced"),
    ("typography.formula", {"tex": "a & b"}, "subset: &"),
    ("typography.math_terms", {"terms": ["x", r"\input{secret}"]}, "not supported: input"),
    ("typography.math_terms", {"terms": [r"\frac{1}{", "2"]}, "unbalanced"),
    ("typography.table", {"entries": [["x", r"\write18{ls}"]]}, "not supported: write"),
])
def test_tex_rendered_parameters_reject_commands_outside_the_subset(component_id, parameters, message):
    result = compiled(component_id, parameters)
    assert not result.valid
    assert any(message in issue.message for issue in result.issues), result.issues


def test_math_terms_may_split_a_group_across_terms():
    result = compiled("typography.math_terms", {"terms": [r"\frac{1}{", "2}", "=", "0.5"]})
    assert result.valid, result.issues
