from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.ai import OpenAIResponsesProvider
from app.catalog import presentation
from app.catalog.presentation import GLOSSARY, GROUPS, ICONS, build_presentation, presentation_issues
from app.main import app
from app.registry import COMPONENT_BY_ID, COMPONENTS
from app.schemas import NodeGraph


def test_every_block_is_fully_presented():
    assert presentation_issues(COMPONENTS) == []


def test_every_glossary_entry_is_used_and_well_formed():
    names = {name for component in COMPONENTS for name in component["parameters"]}
    assert sorted(key for key in GLOSSARY if key.split(":")[0] not in names) == []
    for key, entry in GLOSSARY.items():
        assert entry["group"] in GROUPS, key
        assert entry["help"].endswith("."), key


def test_presentation_shape_for_a_simple_block():
    circle = COMPONENT_BY_ID["geometry.circle"]["presentation"]
    assert circle["icon"] == "circle" and circle["icon"] in ICONS
    assert circle["summary"] == ["radius"]
    assert circle["groups"] == ["Shape", "Style"]
    radius = circle["parameters"]["radius"]
    assert radius["label"] == "Radius" and radius["unit"] == "units" and radius["group"] == "Shape"
    assert radius["widget"] == "number" and radius["step"] == 0.1
    assert circle["parameters"]["color"]["widget"] == "color"
    assert circle["ports"]["outputs"]["object"]["typeLabel"] == "Object"


def test_units_distinguish_radians_from_degrees():
    assert COMPONENT_BY_ID["animation.rotate"]["presentation"]["parameters"]["angle"]["unit"] == "rad"
    assert COMPONENT_BY_ID["animation.rotate"]["presentation"]["parameters"]["angle"]["widget"] == "angle"
    assert COMPONENT_BY_ID["physics.projectile_path"]["presentation"]["parameters"]["angle_degrees"]["unit"] == "°"
    assert COMPONENT_BY_ID["animation.spin_in"]["presentation"]["parameters"]["angle"]["unit"] == "°"
    assert COMPONENT_BY_ID["animation.spin_in"]["presentation"]["parameters"]["angle"]["widget"] == "number"


def test_one_name_with_several_types_resolves_by_type():
    polygon = COMPONENT_BY_ID["geometry.polygon"]["presentation"]["parameters"]["vertices"]
    face = COMPONENT_BY_ID["three_d.polygon_face"]["presentation"]["parameters"]["vertices"]
    ring = COMPONENT_BY_ID["network.highlight_vertices"]["presentation"]["parameters"]["vertices"]
    assert (polygon["widget"], face["widget"], ring["widget"]) == ("point_list", "matrix", "number_list")
    assert face["columnLabels"] == ["x", "y", "z"]


def test_verify_expression_conditions_replace_the_hardcoded_inspector_rules():
    parameters = COMPONENT_BY_ID["control.verify_expression"]["presentation"]["parameters"]
    assert parameters["expression"]["visibleWhen"] == {"inputConnected": "function", "is": False}
    assert parameters["interval"]["visibleWhen"] == {"parameter": "restrict_interval", "equals": [True]}
    assert parameters["point"]["visibleWhen"] == {"parameter": "operation", "equals": ["limit", "derivative_at"]}
    assert parameters["direction"]["visibleWhen"] == {"parameter": "operation", "equals": ["limit"]}
    assert set(parameters["operation"]["optionLabels"]) == {
        "equivalent", "derivative", "derivative_at", "antiderivative", "definite_integral", "limit",
    }


def test_ports_say_what_they_accept():
    tangent = COMPONENT_BY_ID["plot.tangent_at_x"]["presentation"]["ports"]
    assert tangent["inputs"]["graph"]["accepts"] == "a Function Graph"
    assert tangent["inputs"]["axes"]["accepts"] == "a coordinate system"
    assert tangent["outputs"]["line"]["typeLabel"] == "Tangent segment"


def test_parameter_schema_is_untouched():
    # Presentation never leaks into the parameter spec, which validation, the IR and the compiler read.
    allowed = {"type", "default", "min", "max", "options", "max_length", "min_items", "max_items", "min_value", "max_value",
               "min_rows", "max_rows", "min_cols", "max_cols", "tex"}
    for component in COMPONENTS:
        for name, spec in component["parameters"].items():
            assert set(spec) <= allowed, f"{component['id']}.{name}: {sorted(set(spec) - allowed)}"


def test_everyday_words_lead_to_blocks_that_exist():
    assert set(presentation.SEARCH_WORDS) <= set(COMPONENT_BY_ID)
    assert "sine wave" in COMPONENT_BY_ID["geometry.function_graph"]["presentation"]["searchWords"]
    assert COMPONENT_BY_ID["geometry.circle"]["presentation"]["searchWords"] == []


def test_overrides_for_unregistered_blocks_are_rejected():
    with pytest.raises(ValueError, match="unregistered blocks: geometry.no_such_block"):
        presentation.attach([copy.deepcopy(COMPONENT_BY_ID["geometry.circle"])], {"geometry.no_such_block": {}})


@pytest.mark.parametrize(("override", "message"), [
    ({"icon": "sparkles"}, "icon 'sparkles' is not in the icon vocabulary"),
    ({"summary": ["radius", "nope"]}, "summary must name up to three of its own parameters"),
    ({"parameters": {"radius": {"label": ""}}}, "geometry.circle.radius: needs a label"),
    ({"parameters": {"radius": {"help": "Too short"}}}, "geometry.circle.radius: needs a help sentence"),
    ({"parameters": {"radius": {"group": "Misc"}}}, "group 'Misc' is not a known group"),
    ({"parameters": {"radius": {"widget": "matrix"}}}, "widget 'matrix' does not fit type number"),
    ({"parameters": {"radius": {"visibleWhen": {"parameter": "nope", "equals": [1]}}}}, "visibleWhen names a missing parameter"),
    ({"parameters": {"radius": {"visibleWhen": {"inputConnected": "axes", "is": True}}}}, "visibleWhen names a missing input port"),
    ({"parameters": {"nope": {"label": "Nope"}}}, "presentation for unknown parameter(s) nope"),
])
def test_the_gate_reports_each_kind_of_gap(override, message):
    block = copy.deepcopy(COMPONENT_BY_ID["geometry.circle"])
    block["presentation"] = build_presentation(block, override)
    if "nope" in override.get("parameters", {}):
        block["presentation"]["parameters"]["nope"] = override["parameters"]["nope"]
    assert any(message in issue for issue in presentation_issues([block])), presentation_issues([block])


def test_a_slider_needs_a_bounded_parameter():
    block = copy.deepcopy(COMPONENT_BY_ID["geometry.circle"])
    del block["parameters"]["radius"]["max"]
    block["presentation"] = build_presentation(block, {"parameters": {"radius": {"widget": "slider"}}})
    assert any("a slider needs both a minimum and a maximum" in issue for issue in presentation_issues([block]))


def test_api_serves_presentation_with_each_block():
    blocks = TestClient(app).get("/api/components").json()
    assert len(blocks) == len(COMPONENTS)
    assert all(block["presentation"]["icon"] in ICONS for block in blocks)
    polygon = next(block for block in blocks if block["id"] == "geometry.polygon")
    assert polygon["presentation"]["parameters"]["vertices"]["label"] == "Vertices"


def test_presentation_is_never_sent_to_the_model():
    sent: list[str] = []

    class Captured(Exception):
        pass

    class Recorder(OpenAIResponsesProvider):
        def _request_json(self, request_body):
            sent.append(json.dumps(request_body))
            raise Captured

    candidates = [COMPONENT_BY_ID["geometry.circle"], COMPONENT_BY_ID["control.verify_expression"]]
    with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
        provider = Recorder()
        calls = (
            lambda: provider.generate("Draw a circle", candidates, NodeGraph(), [], []),
            lambda: provider.repair("Draw a circle", candidates, NodeGraph(), [], [], [], {}),
            lambda: provider.storyboard("Draw a circle", candidates, [], {}),
            lambda: provider.explain_node(candidates[0], {"radius": 1}, "What does this do?", []),
        )
        for call in calls:
            with pytest.raises(Captured):
                call()
    assert len(sent) == 4
    for body in sent:
        assert "presentation" not in body and "Distance from the center to the edge." not in body


def test_the_editor_draws_every_icon_and_accents_every_category():
    # The icon vocabulary and the category list live here; the editor maps them in apps/web/src/blockVisuals.ts.
    source = (Path(__file__).parents[3] / "apps" / "web" / "src" / "blockVisuals.ts").read_text(encoding="utf-8")

    def keys(name: str) -> set[str]:
        body = source.split(f"const {name}", 1)[1].split("};", 1)[0]
        return set(re.findall(r"'([^']+)':", body))

    assert keys("BLOCK_ICONS") == set(ICONS)
    categories = {component["category"] for component in COMPONENTS}
    assert keys("CATEGORY_ACCENT") == categories
    assert keys("CATEGORY_ICON") == categories


def test_the_block_reference_is_up_to_date():
    from app.catalog import docs

    checked_in = docs.BLOCKS_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert checked_in == docs.render(), "docs/BLOCKS.md is stale: run `python -m app.catalog.docs` in services/api."


def test_release_gate_passes_and_fails_on_a_gap(monkeypatch, capsys):
    from app.catalog import release

    assert release.main() == 0
    assert "Catalog release passed" in capsys.readouterr().out
    broken = copy.deepcopy(COMPONENT_BY_ID["geometry.circle"])
    broken["presentation"]["parameters"]["radius"]["help"] = ""
    monkeypatch.setattr(release, "COMPONENTS", [broken])
    assert release.main() == 1
    assert "geometry.circle.radius: needs a help sentence" in capsys.readouterr().out
