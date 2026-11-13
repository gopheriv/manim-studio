from __future__ import annotations

import pytest

from app.graph_patches import InvalidPatch, VisualRepairSource
from app.ir import IREvent, migrate_editor_scene
from app.visual.layout import assess_layout
from app.schemas import GraphRequest
from app.visual.assessment import MAX_SAMPLES, _geometry_findings, _rgb, sample_plan
from app.visual.contract import FrameSample, NativeLabelFrame, NativeLayoutObject, VisualFinding, VisualReport
from app.visual.repair import _check_candidate


def test_candidate_must_retain_label_measurements_and_clear_overlap() -> None:
    overlap = VisualFinding(code="visual.label_overlap", time=.5, nodeId="left", relatedNodeId="right",
                            evidence="native_bounds", message="Labels overlap.", resolution="Separate the labels.")
    source = VisualRepairSource(jobId="original", candidateIrDigest="candidate", changedNodeId="left",
                                finding=overlap, baselineFindings=[overlap])
    sample = FrameSample(requestedTime=.5, time=.5, reasons=[], foregroundFraction=.1, edges=[],
                         nativeLabelIds=["left", "right"])
    report = VisualReport(status="complete", irDigest="candidate", samples=[sample], checks=[])
    _check_candidate(source, report)

    missing_label = sample.model_copy(update={"native_label_ids": ["left"]})
    with pytest.raises(InvalidPatch, match="original sampled frame"):
        _check_candidate(source, report.model_copy(update={"samples": [missing_label]}))
    reversed_overlap = overlap.model_copy(update={"node_id": "right", "related_node_id": "left"})
    with pytest.raises(InvalidPatch, match="still appears"):
        _check_candidate(source, report.model_copy(update={"findings": [reversed_overlap]}))
    new_overlap = overlap.model_copy(update={"related_node_id": "other"})
    with pytest.raises(InvalidPatch, match="new visual finding"):
        _check_candidate(source, report.model_copy(update={"findings": [new_overlap]}))


def test_sample_budget_keeps_scene_ends_and_temporal_overlap() -> None:
    events = tuple(IREvent(id=f"event-{index}", node_id=f"node-{index}", start=index / 2,
                           duration=1, easing="linear") for index in range(50))
    samples = sample_plan(events, 26, 24)
    assert len(samples) == MAX_SAMPLES
    assert [item.time for item in samples] == sorted({item.time for item in samples})
    assert "scene_start" in samples[0].reasons
    assert "scene_end" in samples[-1].reasons
    overlap_times = [item.time for item in samples if "event_overlap" in item.reasons]
    assert len(overlap_times) == 3
    assert overlap_times[-1] - overlap_times[0] > 12

    touching = (IREvent(id="a", node_id="a", start=.1, duration=.2, easing="linear"),
                IREvent(id="b", node_id="b", start=.3, duration=.4, easing="linear"))
    assert all("event_overlap" not in item.reasons for item in sample_plan(touching, .7, 24))


def test_background_only_pixels_are_flagged_only_when_geometry_should_be_visible() -> None:
    graph = GraphRequest.model_validate({"graph": {
        "nodes": [{"id": "circle", "componentId": "geometry.circle"},
                  {"id": "reveal", "componentId": "animation.fade_in"}],
        "edges": [{"id": "wire", "source": "circle", "target": "reveal"}],
    }, "timeline": [{"nodeId": "reveal", "start": .5, "duration": 1}]})
    ir = migrate_editor_scene(graph.graph, graph.timeline, graph.scene).ir
    assert ir is not None
    background = _rgb(graph.scene.background)
    opening = FrameSample(requestedTime=0, time=0, reasons=["scene_start"], foregroundFraction=0, edges=[])
    supported, expected, findings = _geometry_findings(ir, opening, background, 320, 180)
    assert supported and not expected and not findings

    late = FrameSample(requestedTime=1.4, time=1.4, reasons=["before_event_end"], foregroundFraction=0, edges=[])
    supported, expected, findings = _geometry_findings(ir, late, background, 320, 180)
    assert supported and expected
    assert [(item.code, item.node_id) for item in findings] == [("visual.unexpected_blank", "circle")]


def test_expected_pose_uses_manim_time_and_reports_a_never_visible_object() -> None:
    graph = GraphRequest.model_validate({
        "graph": {"nodes": [{"id": "circle", "componentId": "geometry.circle"},
                            {"id": "reveal", "componentId": "animation.fade_in"}],
                  "edges": [{"id": "wire", "source": "circle", "target": "reveal"}]},
        "timeline": [{"nodeId": "reveal", "start": .8, "duration": .5}],
        "scene": {"frameWidth": 8},
    })
    ir = migrate_editor_scene(graph.graph, graph.timeline, graph.scene).ir
    assert ir is not None
    missing = NativeLayoutObject(nodeId="circle", epoch=1, bounds=None)
    frame = NativeLabelFrame(index=13, requestedTime=1.08, reasons=[], labels=[], objects=[missing], sceneTime=1.3)
    result = assess_layout(ir, {1.083333: frame}, 320, 180)
    assert result.comparisons == 0
    assert result.expected_poses == 1
    finding, = result.findings
    assert finding.code == "visual.object_missing"
    assert finding.time == 1.083333
    assert finding.reference_time is None
    assert finding.reference_bounds_px == (120, 50, 200, 130)


def test_declared_motion_between_samples_does_not_compare_old_and_new_poses() -> None:
    graph = GraphRequest.model_validate({
        "graph": {"nodes": [{"id": "circle", "componentId": "geometry.circle"},
                            {"id": "shift", "componentId": "animation.shift", "parameters": {"x": 1}}],
                  "edges": [{"id": "wire", "source": "circle", "target": "shift"}]},
        "timeline": [{"nodeId": "shift", "start": .5, "duration": .5}],
        "scene": {"frameWidth": 8},
    })
    ir = migrate_editor_scene(graph.graph, graph.timeline, graph.scene).ir
    assert ir is not None
    before = NativeLabelFrame(index=3, requestedTime=.25, reasons=[], labels=[], sceneTime=.25,
                              objects=[NativeLayoutObject(nodeId="circle", epoch=0, bounds=(120, 50, 200, 130))])
    after = NativeLabelFrame(index=12, requestedTime=1, reasons=[], labels=[], sceneTime=1,
                             objects=[NativeLayoutObject(nodeId="circle", epoch=0, bounds=(160, 50, 240, 130))])
    result = assess_layout(ir, {.25: before, 1: after}, 320, 180)
    assert result.comparisons == 0
    assert result.expected_poses == 2
    assert result.findings == []
