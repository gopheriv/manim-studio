"""A renderer that cannot draw a scene is refused before it starts, and every block at fault is named."""
from __future__ import annotations

import ast
from unittest.mock import patch

import pytest
from catalog_fixture_utils import object_fixture
from fastapi.testclient import TestClient

from app import formula_typesetter
from app.compiler import compile_graph
from app.engine import renderer_capabilities
from app.formula_tex import ALLOWED_FORMULA_COMMANDS
from app.ir import typesets_formulas
from app.main import app
from app.registry import COMPONENTS
from app.remote_renderer import effective_default_formulas
from app.render_identity import _typesets_formulas, capture_environment

GRAPH = {"nodes": [{"id": "title", "componentId": "typography.title", "parameters": {"text": "Limits"}},
                   {"id": "f", "componentId": "typography.formula", "parameters": {"tex": r"\frac{1}{x}"}},
                   {"id": "dot", "componentId": "geometry.dot"},
                   *({"id": f"show_{name}", "componentId": "animation.fade_in"} for name in ("title", "f", "dot"))],
         "edges": [{"id": name, "source": name, "target": f"show_{name}"} for name in ("title", "f", "dot")]}
BODY = {"graph": GRAPH, "timeline": [{"nodeId": f"show_{name}", "start": index, "duration": 1}
                                     for index, name in enumerate(("title", "f", "dot"))],
        "scene": {"pixelWidth": 320, "pixelHeight": 180, "frameRate": 10}}
SHEEN = {"graph": {"nodes": [{"id": "dot", "componentId": "geometry.circle"}, {"id": "shine", "componentId": "layout.set_sheen"},
                             {"id": "show", "componentId": "animation.fade_in"}],
                   "edges": [{"id": "a", "source": "dot", "target": "shine"}, {"id": "b", "source": "shine", "target": "show"}]},
         "timeline": [{"nodeId": "show", "start": 0, "duration": 1}], "rendererBackend": "opengl"}
READY = {"cairo": True, "opengl": True, "openglDetail": None, "glRenderer": "Test GPU", "glVersion": "3.3", "tex": True, "colabCli": False}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    with TestClient(app) as test_client:
        yield test_client


def on(**capabilities):
    return patch("app.remote_renderer.renderer_capabilities", return_value={**READY, **capabilities})


def test_the_formula_rule_matches_the_generated_code_of_every_block():
    wrong = []
    for component in COMPONENTS:
        if component["kind"].startswith("animation") or not any(port["type"] == "mobject" for port in component["outputs"]):
            continue
        graph, timeline, scene = object_fixture(component)
        result = compile_graph(graph, timeline, scene)
        lines = {line for entry in result.source_map if entry.node_id == "result" for line in range(entry.start_line, entry.end_line + 1)}
        tree = ast.parse(result.code)
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.lineno in lines]
        seen = set()
        while todo := {call.func.id for call in calls} & functions.keys() - seen:  # Helpers the block calls.
            seen |= todo
            calls += [node for name in todo for node in ast.walk(functions[name])
                      if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
        node = next(node for node in graph.nodes if node.id == "result")
        if typesets_formulas(component["kind"], component["manimSymbols"], node.parameters) != _typesets_formulas(calls):
            wrong.append(component["id"])
    assert wrong == []


def test_every_accepted_formula_command_can_be_typeset_without_latex():
    arguments = {"frac": "{1}{2}", "dfrac": "{1}{2}", "tfrac": "{1}{2}", "binom": "{1}{2}", "left": r"(x\right)",
                 "big": "(", "Big": "(", "bigg": "(", "Bigg": "("}
    for command in ALLOWED_FORMULA_COMMANDS - {"right"}:
        svg = formula_typesetter.typeset(f"\\{command}{arguments.get(command, '{x}')}", "align*")
        assert "<path" in svg and svg.count("<g") == svg.count("</g>"), command
    parts = formula_typesetter.typeset(r"\special{dvisvgm:raw <g id='unique000'>}a^2\special{dvisvgm:raw </g>}", "align*")
    assert "<g id='unique000'>" in parts
    with pytest.raises(formula_typesetter.FormulaUnsupported):
        formula_typesetter.typeset(r"\input{secret}", "align*")


def test_a_missing_latex_names_every_block_and_takes_no_render_slot(client):
    with on(tex=False):
        for path in ("/api/renders", "/api/graphs/preview-frame"):
            response = client.post(path, json={**BODY, "formulas": "latex"})
            assert response.status_code == 422, response.text
            issues = response.json()["detail"]
            assert [(issue["code"], issue["nodeId"]) for issue in issues] == [("render.tex_missing", "title"), ("render.tex_missing", "f")]
            assert "built-in formulas" in issues[0]["resolution"]


def test_a_renderer_without_latex_uses_builtin_formulas_until_latex_is_chosen(client):
    with patch("app.api_support.render_manager._submit_local"):
        with on(tex=False):
            assert client.post("/api/renders", json=BODY).json()["formulas"] == "builtin"
            # Changing another setting is not a choice of formulas.
            client.put("/api/renderer/config", json={"queueMode": "local", "defaultBackend": "auto"})
            assert client.post("/api/renders", json=BODY).json()["formulas"] == "builtin"
            client.put("/api/renderer/config", json={"queueMode": "local", "defaultFormulas": "latex"})
            assert client.post("/api/renders", json=BODY).status_code == 422
    assert effective_default_formulas(False) == "latex"


def test_a_renderer_with_or_of_unknown_latex_keeps_latex(client):
    assert effective_default_formulas(True) == effective_default_formulas(None) == "latex"
    with on(), patch("app.api_support.render_manager._submit_local"):
        assert client.post("/api/renders", json=BODY).json()["formulas"] in (None, "latex")


def test_builtin_formulas_need_no_latex(client):
    with on(tex=False), patch("app.api_support.render_manager._submit_local"):
        response = client.post("/api/renders", json={**BODY, "formulas": "builtin"})
        assert response.status_code == 202 and response.json()["formulas"] == "builtin"
        saved = client.put("/api/renderer/config", json={"queueMode": "local", "defaultFormulas": "builtin"})
        assert saved.status_code == 200 and saved.json()["defaultFormulas"] == "builtin"
        assert client.post("/api/renders", json=BODY).json()["formulas"] == "builtin"
        # A scene without formulas is the same video either way and keeps its place in the cache.
        plain = {**BODY, "graph": {"nodes": [GRAPH["nodes"][2], GRAPH["nodes"][5]], "edges": GRAPH["edges"][2:]}, "timeline": BODY["timeline"][2:]}
        assert client.post("/api/renders", json=plain).json()["formulas"] is None


def test_opengl_is_refused_when_it_does_not_work_or_a_block_cannot_use_it(client):
    with on(opengl=False, openglDetail="no driver."):
        response = client.post("/api/renders", json={**BODY, "rendererBackend": "opengl"})
        assert [issue["code"] for issue in response.json()["detail"]] == ["render.opengl_unavailable"]
    with on():
        response = client.post("/api/renders", json=SHEEN)
        assert [(issue["code"], issue["nodeId"]) for issue in response.json()["detail"]] == [("render.opengl_unsupported", "shine")]


def test_auto_uses_the_graphics_card_only_for_3d(client):
    solid = {"graph": {"nodes": [{"id": "ball", "componentId": "three_d.sphere"}, {"id": "show", "componentId": "animation.fade_in"}],
                       "edges": [{"id": "e", "source": "ball", "target": "show"}]},
             "timeline": [{"nodeId": "show", "start": 0, "duration": 1}]}
    with on() as capabilities, patch("app.api_support.render_manager._submit_local"):
        assert client.put("/api/renderer/config", json={"queueMode": "local", "defaultBackend": "auto"}).json()["defaultBackend"] == "auto"
        assert client.post("/api/renders", json=solid).json()["rendererBackend"] == "opengl"
        assert client.post("/api/renders", json=BODY).json()["rendererBackend"] == "cairo"
        capabilities.return_value = {**READY, "opengl": False}
        assert client.post("/api/renders", json=solid).json()["rendererBackend"] == "cairo"


def test_missing_ffmpeg_is_said_before_the_video_is_drawn(client):
    with on(ffmpeg=False):
        for path, extra in (("/api/renders", {}), ("/api/graphs/preview-frame", {"time": 1})):
            answer = client.post(path, json={**BODY, **extra})
            assert answer.status_code == 422, path
            (issue,) = answer.json()["detail"]
            assert issue["code"] == "render.ffmpeg_missing" and "winget install Gyan.FFmpeg" in issue["resolution"]


def test_compile_and_validate_describe_the_scene(client):
    needs = client.post("/api/graphs/compile", json=BODY).json()["requirements"]
    assert needs["needsTex"] and needs["texNodeIds"] == ["title", "f"] and not needs["needs3d"]
    assert needs["complexity"]["animations"] == 3 and needs["complexity"]["frames"] == 30
    assert client.post("/api/graphs/validate", json=BODY).json()["requirements"]["texNodeIds"] == ["title", "f"]


def test_capabilities_are_tried_and_the_environment_records_the_formula_engine():
    capabilities = renderer_capabilities()
    assert capabilities["opengl"] is False or capabilities["glRenderer"]
    assert ("opengl" in capabilities["verifiedBackends"]) == capabilities["opengl"]
    code = "from manim import *\nMathTex('x')\n"
    builtin = capture_environment(code, formulas="builtin")
    assert builtin.dependencies["formulas"] == formula_typesetter.VERSION and "latex" not in builtin.dependencies
    assert "formulas" not in capture_environment("from manim import *\nDot()\n", formulas="builtin").dependencies


def test_a_hardware_test_that_ran_out_of_time_is_repeated(monkeypatch):
    """A computer that was busy when the API started must not count as one without a graphics card until a restart."""
    from app import engine

    answers = [{"opengl": False, "openglDetail": "busy", "unfinished": True}, {"opengl": True, "openglDetail": None}]
    clock = [100.0]
    monkeypatch.setattr(engine, "_probe_opengl", lambda: answers.pop(0) if len(answers) > 1 else answers[0])
    monkeypatch.setattr(engine, "_probe_nvenc", lambda: False)
    monkeypatch.setattr(engine, "_probe_gpu_name", lambda: None)
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    engine._hardware.cache_clear()
    try:
        first = engine.renderer_capabilities()
        assert first["opengl"] is False and "unfinished" not in first
        assert engine.renderer_capabilities()["opengl"] is False, "not before a minute has passed"
        clock[0] += 61
        assert engine.renderer_capabilities()["opengl"] is True
        clock[0] += 10_000
        assert engine.renderer_capabilities()["verifiedBackends"] == ["cairo", "opengl"]
    finally:
        engine._hardware.cache_clear()
