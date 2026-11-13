from __future__ import annotations

from app.ir import migrate_editor_scene
from app.pipeline.visual_twin import auto_fix, run_twin, to_issues
from app.registry import COMPONENTS
from app.schemas import GraphRequest


def scene(nodes, edges, timeline) -> GraphRequest:
    return GraphRequest.model_validate({"graph": {"nodes": nodes, "edges": edges}, "timeline": timeline})


def twin(request: GraphRequest):
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
    assert analysis.ir is not None, analysis.issues
    return run_twin(analysis.ir)


def text(node_id, x=0.0, y=0.0, value="Hello", size=36):
    return {"id": node_id, "componentId": "typography.text", "parameters": {"text": value, "font_size": size, "x": x, "y": y}}


def write(node_id, target):
    return ({"id": node_id, "componentId": "animation.write"},
            {"id": f"e-{node_id}", "source": target, "target": node_id, "sourceHandle": "object", "targetHandle": "object"})


def test_a_well_placed_scene_passes():
    w1, e1 = write("w1", "title")
    request = scene([text("title", y=2.5, value="Area under a curve"), w1,
                     {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": 1}},
                     {"id": "draw", "componentId": "animation.create"}],
                    [e1, {"id": "e2", "source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
                    [{"nodeId": "w1", "start": 0, "duration": 1}, {"nodeId": "draw", "start": 1, "duration": 1}])
    report = twin(request)
    assert report.passed, report.findings
    assert report.estimated_nodes == 2 and report.samples >= 8 and report.duration == 2


def test_offscreen_label_is_an_error_and_auto_fix_brings_it_inside():
    w1, e1 = write("w1", "note")
    request = scene([text("note", x=9, y=0), w1], [e1], [{"nodeId": "w1", "start": 0, "duration": 1}])
    report = twin(request)
    assert not report.passed
    assert [(item.code, item.node_id) for item in report.findings] == [("twin.offscreen", "note")]
    issues = to_issues(report, request)
    assert issues[0].code == "parameter.layout" and {"x", "y", "font_size"} <= set(issues[0].parameters)
    fixed, changes = auto_fix(request, report)
    assert changes and twin(fixed).passed


def test_overlapping_labels_are_separated():
    w1, e1 = write("w1", "first")
    w2, e2 = write("w2", "second")
    request = scene([text("first", value="Derivative"), text("second", value="Slope"), w1, w2], [e1, e2],
                    [{"nodeId": "w1", "start": 0, "duration": 1}, {"nodeId": "w2", "start": 1, "duration": 1}])
    report = twin(request)
    overlap = [item for item in report.findings if item.code == "twin.overlap"]
    assert overlap and overlap[0].node_id == "second" and overlap[0].related_node_id == "first"
    fixed, _ = auto_fix(request, report)
    assert not [item for item in twin(fixed).findings if item.code == "twin.overlap"]


def test_empty_stretch_and_unused_object_are_reported():
    request = scene([
        {"id": "circle", "componentId": "geometry.circle"},
        {"id": "draw", "componentId": "animation.create"},
        {"id": "hide", "componentId": "animation.fade_out"},
        text("late", y=-2), {"id": "show", "componentId": "animation.write"},
        text("unused", y=3),
    ], [
        {"id": "a", "source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"},
        {"id": "b", "source": "circle", "target": "hide", "sourceHandle": "object", "targetHandle": "object"},
        {"id": "c", "source": "late", "target": "show", "sourceHandle": "object", "targetHandle": "object"},
    ], [{"nodeId": "draw", "start": 0, "duration": 1}, {"nodeId": "hide", "start": 1, "duration": 1},
        {"nodeId": "show", "start": 4, "duration": 1}])
    codes = {(item.code, item.node_id) for item in twin(request).findings}
    assert ("twin.empty_frame", None) in codes
    assert ("twin.never_visible", "unused") in codes


def test_moving_an_object_off_frame_is_caught_mid_animation():
    request = scene([
        {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": 0.5}},
        {"id": "draw", "componentId": "animation.create"},
        {"id": "move", "componentId": "animation.shift", "parameters": {"x": 12, "y": 0}},
    ], [
        {"id": "a", "source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"},
        {"id": "b", "source": "circle", "target": "move", "sourceHandle": "object", "targetHandle": "object"},
    ], [{"nodeId": "draw", "start": 0, "duration": 1}, {"nodeId": "move", "start": 1, "duration": 2}])
    findings = twin(request).findings
    assert any(item.code == "twin.offscreen" and item.node_id == "circle" and item.time > 1 for item in findings)


def test_blocks_it_cannot_size_are_coverage_gaps_not_passes():
    handled = {"text", "formula", "math_terms", "text_bullet_list", "text_title", "text_callout", "circle", "dot", "ellipse",
               "square", "rectangle", "polygon", "line", "axes", "number_plane", "scalar_tracker"}
    component = next(item for item in COMPONENTS if item["executionBehavior"] == "object" and item["kind"] not in handled
                     and not any(port["required"] for port in item["inputs"]))
    request = scene([{"id": "thing", "componentId": component["id"]}, {"id": "draw", "componentId": "animation.create"}],
                    [{"id": "a", "source": "thing", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
                    [{"nodeId": "draw", "start": 0, "duration": 1}])
    report = twin(request)
    assert [gap.node_id for gap in report.gaps] == ["thing"]


def test_transform_targets_are_not_reported_as_never_shown():
    w1, e1 = write("w1", "before")
    request = scene([text("before", value="Rise / run"), text("after", value="Slope = 2"), w1,
                     {"id": "morph", "componentId": "animation.transform"}],
                    [e1, {"id": "s", "source": "before", "target": "morph", "sourceHandle": "object", "targetHandle": "object"},
                     {"id": "t", "source": "after", "target": "morph", "sourceHandle": "object", "targetHandle": "target"}],
                    [{"nodeId": "w1", "start": 0, "duration": 1}, {"nodeId": "morph", "start": 1, "duration": 1}])
    assert not [item for item in twin(request).findings if item.code == "twin.never_visible"]
