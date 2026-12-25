from __future__ import annotations

from app.ir import migrate_editor_scene
from app.pipeline.visual_twin import auto_fix, run_twin, to_issues, unsized_components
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
    unchanged, changes = auto_fix(request, report, protected={"note"})
    assert not changes and unchanged == request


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


def test_held_labels_check_overlap_once_without_losing_new_arrivals(monkeypatch):
    from app.pipeline import visual_twin

    calls = []
    overlap = visual_twin._overlap

    def counted(left, right):
        calls.append((left, right))
        return overlap(left, right)

    monkeypatch.setattr(visual_twin, "_overlap", counted)
    nodes, edges, timeline = [], [], []
    for index, name in enumerate(("first", "second", "third")):
        w, e = write(f"w{index}", name)
        nodes.extend((text(name), w))
        edges.append(e)
        timeline.append({"nodeId": w["id"], "start": index * 2, "duration": 2})
    report = twin(scene(nodes, edges, timeline))
    assert report.samples > 20
    assert [(f.node_id, f.related_node_id, f.time) for f in report.findings] == [
        ("second", "first", 2), ("third", "first", 4), ("third", "second", 4)]
    # Only the reveal frames need collision tests: one pair, then three pairs.
    assert len(calls) == 4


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
    # Held geometry before the move must not mask the first crossing during motion.
    assert [(f.code, f.time, f.bounds) for f in findings if f.node_id == "circle"] == [
        ("twin.offscreen", 2.5, (8.5, -0.5, 9.5, 0.5)), ("twin.clipped", 2.25, (7.0, -0.5, 8.0, 0.5))]


def test_blocks_it_cannot_size_are_coverage_gaps_not_passes():
    unsized = set(unsized_components())
    component = next(item for item in COMPONENTS if item["id"] in unsized and not any(port["required"] for port in item["inputs"]))
    request = scene([{"id": "thing", "componentId": component["id"]}, {"id": "draw", "componentId": "animation.create"}],
                    [{"id": "a", "source": "thing", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
                    [{"nodeId": "draw", "start": 0, "duration": 1}])
    report = twin(request)
    assert [gap.node_id for gap in report.gaps] == ["thing"]


def test_a_block_it_has_no_rule_for_takes_its_size_from_fast_geometry():
    request = scene([{"id": "thing", "componentId": "geometry.star", "parameters": {"outer_radius": 5}}, {"id": "draw", "componentId": "animation.create"}],
                    [{"id": "a", "source": "thing", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
                    [{"nodeId": "draw", "start": 0, "duration": 1}])
    report = twin(request)
    assert not report.gaps
    assert [item.node_id for item in report.findings] == ["thing"], report.findings


def test_transform_targets_are_not_reported_as_never_shown():
    w1, e1 = write("w1", "before")
    request = scene([text("before", value="Rise / run"), text("after", value="Slope = 2"), w1,
                     {"id": "morph", "componentId": "animation.transform"}],
                    [e1, {"id": "s", "source": "before", "target": "morph", "sourceHandle": "object", "targetHandle": "object"},
                     {"id": "t", "source": "after", "target": "morph", "sourceHandle": "object", "targetHandle": "target"}],
                    [{"nodeId": "w1", "start": 0, "duration": 1}, {"nodeId": "morph", "start": 1, "duration": 1}])
    assert not [item for item in twin(request).findings if item.code == "twin.never_visible"]


def test_coordinate_label_follows_axes_moved_before_it_appears():
    # (1, 1) on these axes is scene (0.75, -0.5) before the move and (-2.75, -0.3) after it. A note placed just
    # right of the moved point is overlapped only if the label followed the axes.
    def build(shift_x):
        w, e = write("w_note", "note")
        return scene([
            {"id": "axes", "componentId": "geometry.axes",
             "parameters": {"x_min": -1.5, "x_max": 2, "y_min": -1.5, "y_max": 4.5, "x_length": 3.5, "y_length": 6}},
            {"id": "draw", "componentId": "animation.create"},
            {"id": "move", "componentId": "animation.shift", "parameters": {"x": shift_x, "y": 0.2}},
            {"id": "mark", "componentId": "typography.coordinate_label", "parameters": {"x": 1, "y": 1, "label": "(1, 1)", "direction": "right"}},
            {"id": "show", "componentId": "animation.write"},
            text("note", x=-1.6, y=-0.3, value="here"), w,
        ], [
            {"id": "a", "source": "axes", "target": "draw"}, {"id": "b", "source": "axes", "target": "move"},
            {"id": "c", "source": "axes", "target": "mark", "targetHandle": "axes"}, {"id": "d", "source": "mark", "target": "show"}, e,
        ], [{"nodeId": "draw", "start": 0, "duration": 1}, {"nodeId": "move", "start": 1, "duration": 1},
            {"nodeId": "w_note", "start": 1.5, "duration": 0.5}, {"nodeId": "show", "start": 2, "duration": 1}])

    def overlapped(shift_x):
        return any(item.code == "twin.overlap" and {item.node_id, item.related_node_id} == {"mark", "note"}
                   for item in twin(build(shift_x)).findings)

    assert overlapped(-3.5)
    assert not overlapped(0)


def test_point_labels_stacked_under_a_formula_are_caught_and_adjustable():
    formula = {"id": "formula", "componentId": "typography.formula", "parameters": {"tex": "f(x)=x^2", "x": 4, "y": 2}}
    w1, e1 = write("w1", "formula")
    first = {"id": "first", "componentId": "typography.point_label", "parameters": {"label": "f'(x) = 2x", "direction": "down", "buff": 0.1}}
    second = {"id": "second", "componentId": "typography.point_label", "parameters": {"label": "(1, 1)", "direction": "down", "buff": 0.1}}
    w2, e2 = write("w2", "first")
    w3, e3 = write("w3", "second")
    request = scene([formula, w1, first, second, w2, w3],
                    [e1, e2, e3, {"id": "p1", "source": "formula", "target": "first", "targetHandle": "point"},
                     {"id": "p2", "source": "formula", "target": "second", "targetHandle": "point"}],
                    [{"nodeId": "w1", "start": 0, "duration": 1}, {"nodeId": "w2", "start": 1, "duration": 1},
                     {"nodeId": "w3", "start": 2, "duration": 1}])
    report = twin(request)
    overlap = [item for item in report.findings if item.code == "twin.overlap" and item.severity == "error"]
    assert overlap and overlap[0].node_id == "second" and overlap[0].related_node_id == "first"
    issue = next(item for item in to_issues(report, request) if item.node_id == "second")
    assert set(issue.parameters) == {"direction", "buff"}


def test_auto_fix_keeps_moves_within_the_parameter_range():
    # A twin box far to the right of a block's own x (a poor size estimate) used to move it past x's minimum of -12,
    # which made the scene invalid and ended an AI run after all its beats were built.
    from app.pipeline.visual_twin import TwinFinding, TwinReport, auto_fix

    scene = GraphRequest.model_validate({"graph": {"nodes": [
        {"id": "note", "componentId": "typography.text", "parameters": {"text": "Check", "x": 0, "y": 0}}], "edges": []}})
    finding = TwinFinding(code="twin.offscreen", severity="error", time=0, nodeId="note", message="Off screen.",
                          resolution="Move it.", bounds=(10.0, 0.0, 20.0, 1.0))
    report = TwinReport(passed=False, duration=1, frameWidth=14.222, frameHeight=8, samples=1, quantum=0.25,
                        estimatedNodes=1, findings=[finding], gaps=[])
    fixed, changes = auto_fix(scene, report)
    assert changes and fixed.graph.nodes[0].parameters["x"] == -12
