from __future__ import annotations

import dataclasses
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.pipeline.msir import MathStoryboard, beat_prompt, storyboard_schema
from app.pipeline.orchestrator import Pipeline, PipelineRequest, PipelineTools, _frame_times
from app.schemas import GeneratedGraphAddition, GraphGenerationResponse, GraphNode, GraphRequest, TimelineEvent
from app.visual.vision_review import VisionFinding

STORYBOARD = {
    "schemaVersion": "m2m.msir.v1", "title": "Area under a curve", "learningGoal": "See the integral as area.",
    "audience": "High school", "beats": [
        {"id": "intro", "title": "Name the idea", "narration": "We measure area.", "durationSeconds": 1,
         "objects": [{"id": "title", "role": "label", "description": "Title text", "componentHint": "typography.text",
                      "region": "top"}],
         "actions": [{"verb": "introduce", "targets": ["title"], "description": "Write the title"}], "claims": []},
        {"id": "shape", "title": "Draw a region", "narration": "A circle stands in for the region.", "durationSeconds": 1,
         "objects": [{"id": "region", "role": "shape", "description": "A circle", "componentHint": "not.registered",
                      "region": "center"}],
         "actions": [{"verb": "introduce", "targets": ["region"], "description": "Create it"}],
         "claims": [{"kind": "integral", "statement": "Area of unit circle is pi"}]},
    ],
}


def _append(scene: GraphRequest, nodes: list[dict], edges: list[dict], events: list[tuple[str, float]]) -> GraphGenerationResponse:
    start = max((event.start + event.duration for event in scene.timeline), default=0)
    graph = scene.graph.model_copy(update={
        "nodes": [*scene.graph.nodes, *(GraphNode.model_validate(node) for node in nodes)],
        "edges": [*scene.graph.edges, *(type(scene.graph).model_validate({"nodes": [], "edges": [edge]}).edges[0] for edge in edges)],
    })
    timeline = [*scene.timeline, *(TimelineEvent(nodeId=node_id, start=start + offset, duration=1) for node_id, offset in events)]
    return GraphGenerationResponse(graph=graph, timeline=timeline, summary="beat", retrievedComponents=[])


class FakeTools:
    def __init__(self, *, title_x: float = 0.0, vision_issue: bool = False, stop_at: str | None = None,
                 fail_beat: int | None = None, fail_once: bool = False, hide: str | None = None):
        self.stages: list[str] = []
        self.renders = 0
        self.repairs: list[list] = []
        self.prompts: list[str] = []
        self.title_x, self.vision_issue, self.stop_at, self.fail_beat, self.fail_once = title_x, vision_issue, stop_at, fail_beat, fail_once
        self.hide = hide  # "once" or "always": beat 2 adds its circle without any animation showing it

    def generate(self, request):
        self.prompts.append(request.prompt)
        beat = int(request.prompt.split("Beat ", 1)[1].split("/", 1)[0])
        scene = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)
        retried = "previous attempt was rejected" in request.prompt
        if self.fail_beat == beat and not (self.fail_once and retried):
            raise HTTPException(status_code=422, detail=[{"code": "parameter.invalid", "nodeId": "tangent",
                                                          "message": "'start' must contain exactly two finite numbers."}])
        if beat == 1:
            return _append(scene, [{"id": "title", "componentId": "typography.text",
                                    "parameters": {"text": "Area", "font_size": 36, "x": self.title_x, "y": 3}},
                                   {"id": "write_title", "componentId": "animation.write"}],
                           [{"id": "e1", "source": "title", "target": "write_title"}], [("write_title", 0)])
        if self.hide == "always" or (self.hide == "once" and not retried):
            return _append(scene, [{"id": "region", "componentId": "geometry.circle"},
                                   {"id": "shift_title", "componentId": "animation.shift"}],
                           [{"id": "shift", "source": "title", "target": "shift_title"}], [("shift_title", 0)])
        return _append(scene, [{"id": "region", "componentId": "geometry.circle"}, {"id": "draw", "componentId": "animation.create"}],
                       [{"id": "e2", "source": "region", "target": "draw"}], [("draw", 0)])

    def local_repair(self, scene, issues, prompt):
        self.repairs.append(issues)
        nodes = [node.model_copy(update={"parameters": {**node.parameters, "x": 0, "y": 2.5}}) if node.id == "title" else node
                 for node in scene.graph.nodes]
        return scene.model_copy(update={"graph": scene.graph.model_copy(update={"nodes": nodes})}), "Moved the title."

    def checkpoint(self, stage, state):
        self.stages.append(stage)
        if stage == self.stop_at:
            raise HTTPException(status_code=409, detail="This proposal run has stopped.")

    def render(self, scene, compiled, analysis):
        self.renders += 1
        return f"job-{self.renders}"

    def vision(self, manifest, objective):
        issues = [VisionFinding(type="overlap", frameId="frame-1", nodeId="title", severity="high",
                                description="Title covers the circle.", time=1.0)] if self.vision_issue and self.renders == 1 else []
        return SimpleNamespace(status="needs_revision" if issues else "clear", model="fixture-vision", issues=issues)

    def tools(self, *, vision: bool = True) -> PipelineTools:
        provider = SimpleNamespace(storyboard=lambda prompt, candidates, evidence, scene: STORYBOARD)
        return PipelineTools(
            provider=provider, generate=self.generate, local_repair=self.local_repair, render=self.render,
            job=lambda job_id: SimpleNamespace(status="succeeded", diagnostics=[]),
            manifest=lambda job_id: SimpleNamespace(revision=job_id, visual_report=SimpleNamespace(status="complete", findings=[])),
            visual_repair=lambda scene, manifest, index: None, vision=self.vision if vision else None,
            checkpoint=self.checkpoint, sleep=lambda seconds: None)


def request() -> PipelineRequest:
    return PipelineRequest(graph={"nodes": [], "edges": []}, prompt="Show the area under a curve", projectId="p", sceneId="s")


def test_msir_normalizes_hints_and_schema_is_strict():
    storyboard = MathStoryboard.model_validate(STORYBOARD).normalized()
    assert storyboard.beats[1].objects[0].component_hint is None
    assert storyboard.beats[0].objects[0].component_hint == "typography.text"
    schema = storyboard_schema(["typography.text"])
    assert schema["additionalProperties"] is False and set(schema["required"]) == set(schema["properties"])
    assert schema["properties"]["beats"]["items"]["properties"]["narration"]["minLength"] == 1
    prompt = beat_prompt(storyboard, 1)
    assert "Beat 2/2" in prompt and "supplies claim check blocks" in prompt and len(prompt) <= 1200


def test_pipeline_runs_every_stage_and_reports_progress():
    fake = FakeTools()
    outcome = Pipeline(request(), fake.tools(vision=False)).run()
    assert [stage for stage in dict.fromkeys(fake.stages)] == ["storyboarding", "lowering", "validating", "simulating",
                                                              "rendering_preview", "inspecting"]
    state = outcome.state
    assert [beat["status"] for beat in state["beats"]] == ["lowered", "lowered"]
    assert state["beats"][0]["nodeIds"] == ["title", "write_title"] and state["beats"][1]["start"] == 1
    assert state["twin"]["passed"] and state["preview"]["status"] == "succeeded"
    assert state["vision"]["status"] == "skipped"
    assert outcome.preview_job_id == "job-1" and fake.renders == 1
    assert {node.id for node in outcome.candidate.graph.nodes} == {"title", "write_title", "region", "draw"}


def test_twin_findings_are_fixed_before_rendering():
    fake = FakeTools(title_x=9)
    outcome = Pipeline(request(), fake.tools(vision=False)).run()
    assert outcome.state["twinHistory"][0]["passed"] is False and outcome.state["twin"]["passed"] is True
    assert outcome.state["autoFixes"] and fake.renders == 1
    title = next(node for node in outcome.candidate.graph.nodes if node.id == "title")
    assert abs(title.parameters["x"]) < 7


def test_vision_findings_drive_a_targeted_repair_and_one_confirming_render():
    fake = FakeTools(vision_issue=True)
    outcome = Pipeline(request(), fake.tools()).run()
    assert fake.renders == 2 and outcome.preview_job_id == "job-2"
    issue = fake.repairs[-1][0]
    assert issue.code == "parameter.layout" and issue.node_id == "title" and "x" in issue.parameters
    assert outcome.state["repairs"][-1]["stage"] == "inspecting"


def test_the_moments_the_model_was_shown_are_reported_once_and_in_order():
    assert _frame_times(SimpleNamespace(frames=[SimpleNamespace(time=time) for time in (2.0, 0.5, 2.0)])) == [0.5, 2.0]
    assert _frame_times(SimpleNamespace(frames=None)) == []


def test_stopping_is_never_swallowed():
    fake = FakeTools(stop_at="simulating")
    with pytest.raises(HTTPException) as raised:
        Pipeline(request(), fake.tools()).run()
    assert raised.value.status_code == 409


def test_a_failed_beat_makes_the_lesson_partial():
    # A failed first beat no longer ends the run; test_trustworthy_lessons covers that and a run with no built beat.
    fake = FakeTools(fail_beat=2)
    partial = Pipeline(request(), fake.tools(vision=False)).run()
    assert [beat["status"] for beat in partial.state["beats"]] == ["lowered", "failed"]
    assert partial.state["beats"][1]["attempts"] == 2 and "'start'" in partial.state["beats"][1]["detail"]
    assert partial.summary.startswith("Partial lesson. ") and "1 of 2 beats" in partial.summary
    assert partial.state["lesson"]["problems"][0]["kind"] == "beat_dropped"


class StoryboardProvider:
    def storyboard(self, prompt, candidates, evidence, scene):
        return STORYBOARD

    def generate(self, prompt, candidates, graph, timeline, evidence):
        start = max((event.start + event.duration for event in timeline), default=0)
        index = len(graph.nodes)
        assert "typography.text" in {item["id"] for item in candidates} or "geometry.circle" in {item["id"] for item in candidates}
        if "typography.text" in prompt:
            return GeneratedGraphAddition.model_validate({
                "nodes": [{"id": "title", "componentId": "typography.text",
                           "parameters": [{"name": "text", "value": "Area"}, {"name": "y", "value": 3}]},
                          {"id": "write_title", "componentId": "animation.write", "parameters": []}],
                "edges": [{"source": "title", "target": "write_title", "sourceHandle": "object", "targetHandle": "object"}],
                "timeline": [{"nodeId": "write_title", "start": start, "duration": 1}],
                "summary": "Write the title.",
            })
        return GeneratedGraphAddition.model_validate({
            "nodes": [{"id": f"circle{index}", "componentId": "geometry.circle",
                       "parameters": [{"name": "radius", "value": 0.5 + index / 10}]},
                      {"id": f"draw{index}", "componentId": "animation.create", "parameters": []}],
            "edges": [{"source": f"circle{index}", "target": f"draw{index}", "sourceHandle": "object", "targetHandle": "object"}],
            "timeline": [{"nodeId": f"draw{index}", "start": start, "duration": 1}],
            "summary": "Draw a circle.",
        })


def test_pipeline_run_api_reaches_review_with_a_linked_preview(monkeypatch):
    from app.routers import pipeline as pipeline_routes

    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", "openai")
    monkeypatch.setenv("MANIM_STUDIO_PIPELINE_VISION", "off")
    original = pipeline_routes.build_tools

    def tools(request, provider):
        real = original(request, provider)
        return dataclasses.replace(
            real, render=lambda scene, compiled, analysis: "preview-job",
            job=lambda job_id: SimpleNamespace(status="succeeded", diagnostics=[]),
            manifest=lambda job_id: SimpleNamespace(revision=job_id, visual_report=SimpleNamespace(status="complete", findings=[])),
            sleep=lambda seconds: None)

    with (patch("app.routers.ai.configured_provider", return_value=StoryboardProvider()),
          patch("app.model_gateway.resolve_openai_model"),
          patch.object(pipeline_routes, "build_tools", side_effect=tools), TestClient(app) as client):
        started = client.post("/api/ai/pipeline-runs", json={"graph": {"nodes": [], "edges": []}, "prompt": "Area under a curve",
                                                               "projectId": "project-1", "sceneId": "scene-1"})
        assert started.status_code == 202, started.text
        run_id = started.json()["id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            run = client.get(f"/api/ai/proposal-runs/{run_id}").json()
            if run["status"] not in {"created", "storyboarding", "lowering", "retrieving", "proposing", "validating",
                                     "repairing", "simulating", "rendering_preview", "inspecting"}:
                break
            time.sleep(0.2)
    assert run["status"] == "ready_for_review", run
    assert run["mode"] == "pipeline" and run["pipeline"]["storyboard"]["title"] == "Area under a curve"
    assert [beat["status"] for beat in run["pipeline"]["beats"]] == ["lowered", "lowered"]
    assert len(run["proposal"]["graph"]["nodes"]) == 4
    assert run["candidateRenderJobId"] == "preview-job"
    # The final state is published: the inspection stage ran after the last stage checkpoint.
    assert run["pipeline"]["vision"]["status"] == "skipped"
    assert [entry["stage"] for entry in run["pipeline"]["log"]][-1] == "inspecting"


def test_pipeline_requires_a_configured_model(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with TestClient(app) as client:
        response = client.post("/api/ai/pipeline-runs", json={"graph": {"nodes": [], "edges": []}, "prompt": "Area under a curve"})
    assert response.status_code == 503


def test_a_rejected_beat_is_retried_with_the_rejection_reason():
    fake = FakeTools(fail_beat=2, fail_once=True)
    outcome = Pipeline(request(), fake.tools(vision=False)).run()
    assert [beat["status"] for beat in outcome.state["beats"]] == ["lowered", "lowered"]
    retry = fake.prompts[-1]
    assert "previous attempt was rejected" in retry and "'start' must contain exactly two finite numbers." in retry
    assert "(blocks: tangent)" in retry and len(retry) <= 1200


def test_a_beat_whose_new_objects_are_never_shown_is_retried_with_that_reason():
    fake = FakeTools(hide="once")
    outcome = Pipeline(request(), fake.tools(vision=False)).run()
    assert "never shown: region" in fake.prompts[-1] and "animation.create" in fake.prompts[-1]
    beat = outcome.state["beats"][1]
    assert beat["status"] == "lowered" and beat["attempts"] == 2 and "hiddenObjects" not in beat
    assert {event.node_id for event in outcome.candidate.timeline} >= {"draw"}


def test_a_beat_that_still_hides_objects_after_its_retry_is_kept_and_reported():
    outcome = Pipeline(request(), FakeTools(hide="always").tools(vision=False)).run()
    beat = outcome.state["beats"][1]
    assert beat["status"] == "lowered" and beat["attempts"] == 2 and beat["hiddenObjects"] == ["region"]


def test_a_layout_edit_that_breaks_validation_is_discarded_not_fatal(monkeypatch):
    # From a live run: an automatic layout fix moved a block past its parameter range; the twin then rejected the scene
    # and the whole lesson failed after every beat had been built.
    from app.pipeline import orchestrator

    def invalid_fix(scene, report, *, protected=None):
        nodes = [node.model_copy(update={"parameters": {**node.parameters, "x": -50}}) if node.id == "title" else node
                 for node in scene.graph.nodes]
        return scene.model_copy(update={"graph": scene.graph.model_copy(update={"nodes": nodes})}), ["Moved the title."]

    monkeypatch.setattr(orchestrator, "auto_fix", invalid_fix)
    outcome = Pipeline(request(), FakeTools(title_x=9).tools(vision=False)).run()
    assert outcome.preview_job_id == "job-1"
    assert outcome.state["twin"]["passed"] is False and outcome.state["autoFixes"] == []
    title = next(node for node in outcome.candidate.graph.nodes if node.id == "title")
    assert title.parameters["x"] == 9
