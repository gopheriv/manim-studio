"""Claim and lesson outcomes, safe starts, Stop and timeouts that reach renders, and re-checked repairs."""
from __future__ import annotations

import copy
import dataclasses
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import api_support
from app.db import session_scope
from app.main import app
from app.models import ProposalRunRecord
from app.pipeline.lesson import bind_claim
from app.pipeline.msir import MathStoryboard, MSIRClaim, beat_prompt
from app.pipeline.orchestrator import Pipeline, PipelineRequest, PipelineTools
from app.rendering.recovery_wakeup import FALLBACK_SECONDS
from app.schemas import GeneratedGraphAddition, GraphGenerationResponse, GraphNode, GraphRequest, TimelineEvent
from app.visual.contract import FrameSample, VisualFinding
from app.visual.vision_review import VisionFinding


def _beat(beat_id: str, title: str, claims: list[dict]) -> dict:
    return {"id": beat_id, "title": title, "narration": f"{title}.", "durationSeconds": 1,
            "objects": [{"id": f"{beat_id}_label", "role": "label", "description": title, "componentHint": "typography.text",
                         "region": "top"}],
            "actions": [{"verb": "introduce", "targets": [f"{beat_id}_label"], "description": "Write it"}], "claims": claims}


LESSON = {
    "schemaVersion": "m2m.msir.v1", "title": "Derivative of x squared", "learningGoal": "See f'(1) = 2 as a slope.",
    "audience": "High school", "beats": [
        _beat("graph", "Draw the parabola", []),
        _beat("slope", "Find the slope", [
            {"kind": "derivative", "statement": "d/dx(x**2) = 2*x",
             "check": {"operation": "derivative", "expression": "x**2", "expected": "2*x", "subjectId": "text2"}},
            {"kind": "other", "statement": "The tangent at x = 1 has slope 2", "required": False},
        ]),
        _beat("value", "Evaluate at one", [{"kind": "equation", "statement": "f(1) = 1", "required": False}]),
    ],
}
CHECK = {"componentId": "control.verify_expression",
         "parameters": {"expression": "x**2", "operation": "derivative", "expected": "2*x"}}


def _append(scene: GraphRequest, nodes: list[dict], edges: list[dict], events: list[str]) -> GraphGenerationResponse:
    start = max((event.start + event.duration for event in scene.timeline), default=0)
    graph = scene.graph.model_copy(update={
        "nodes": [*scene.graph.nodes, *(GraphNode.model_validate(node) for node in nodes)],
        "edges": [*scene.graph.edges, *(type(scene.graph).model_validate({"nodes": [], "edges": [edge]}).edges[0] for edge in edges)],
    })
    timeline = [*scene.timeline, *(TimelineEvent(nodeId=node_id, start=start, duration=1) for node_id in events)]
    return GraphGenerationResponse(graph=graph, timeline=timeline, summary="beat", retrievedComponents=[])


class LessonTools:
    """A model, renderer and vision reviewer stand-in. The compiler and the exact maths checks are real."""

    def __init__(self, *, check_id: str | None = None, disprove_first: bool = False, drop: frozenset[int] = frozenset(),
                 render_status: str = "succeeded", vision: list[list[str]] | None = None, stop_after_waits: int | None = None,
                 clock_step: float = 0.0, storyboard: dict | None = None):
        self.check_id, self.disprove_first, self.drop = check_id, disprove_first, drop
        self.render_status, self.vision_script, self.stop_after_waits = render_status, vision, stop_after_waits
        self.clock_step, self.now, self.waits = clock_step, 0.0, 0
        self.storyboard_data = storyboard or LESSON
        self.renders: list[str] = []
        self.cancelled: list[str] = []
        self.vision_calls = 0

    def generate(self, request):
        beat = int(request.prompt.split("Beat ", 1)[1].split("/", 1)[0])
        retried = "previous attempt was rejected" in request.prompt
        if beat in self.drop:
            raise HTTPException(status_code=422, detail=[{"code": "parameter.invalid", "nodeId": "label",
                                                          "message": "'text' must be non-empty text."}])
        if beat == 2 and self.disprove_first and not retried:
            raise HTTPException(status_code=422, detail=[{
                "code": "math.disproved", "nodeId": self.check_id, "property": "derivative",
                "message": "The derivative of x**2 is 2*x, not 3*x."}])
        scene = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)
        claim_text = next((claim["statement"] for claim in self.storyboard_data["beats"][beat - 1]["claims"]
                           if (claim.get("check") or {}).get("subjectId") == f"text{beat}"), f"Beat {beat}")
        nodes = [{"id": f"text{beat}", "componentId": "typography.text",
                  "parameters": {"text": claim_text, "font_size": 30, "x": -2, "y": 3 - beat * 1.5}},
                 {"id": f"write{beat}", "componentId": "animation.write"}]
        if beat == 2 and self.check_id and not (self.disprove_first and retried):
            nodes.append({"id": self.check_id, **copy.deepcopy(CHECK)})
        return _append(scene, nodes, [{"id": f"e{beat}", "source": f"text{beat}", "target": f"write{beat}"}], [f"write{beat}"])

    def local_repair(self, scene, issues, prompt):
        nodes = [node.model_copy(update={"parameters": {**node.parameters, "x": 3}}) if node.id == "text1" else node
                 for node in scene.graph.nodes]
        return scene.model_copy(update={"graph": scene.graph.model_copy(update={"nodes": nodes})}), "Moved the label."

    def checkpoint(self, stage, state):
        if stage == "rendering_preview" and self.stop_after_waits is not None:
            self.waits += 1
            if self.waits > self.stop_after_waits:
                raise HTTPException(status_code=409, detail="This proposal run has stopped.")

    def render(self, scene, compiled, analysis):
        self.renders.append(f"job-{len(self.renders) + 1}")
        return self.renders[-1]

    def job(self, job_id):
        return SimpleNamespace(status=self.render_status, diagnostics=[])

    def vision(self, manifest, objective):
        self.vision_calls += 1
        script = self.vision_script or []
        nodes = script[self.vision_calls - 1] if self.vision_calls <= len(script) else []
        issues = [VisionFinding(type="overlap", frameId="frame-1", nodeId=node, severity="high",
                                description=f"{node or 'A curve'} overlaps another label.", time=1.0) for node in nodes]
        return SimpleNamespace(status="needs_revision" if issues else "clear", model="fixture-vision", issues=issues)

    def clock(self):
        self.now += self.clock_step
        return self.now

    def tools(self) -> PipelineTools:
        provider = SimpleNamespace(storyboard=lambda prompt, candidates, evidence, scene: self.storyboard_data)
        return PipelineTools(
            provider=provider, generate=self.generate, local_repair=self.local_repair, render=self.render, job=self.job,
            manifest=lambda job_id: lesson_manifest(job_id),
            visual_repair=lambda scene, manifest, index: None,
            vision=self.vision if self.vision_script is not None else None, checkpoint=self.checkpoint,
            sleep=lambda seconds: None, clock=self.clock, cancel=self.cancelled.append)


def lesson_manifest(job_id, *, findings=(), status="complete"):
    samples = [FrameSample(time=at, requestedTime=at, reasons=[], foregroundFraction=.2, edges=[],
                           framedObjectIds=[node], labelSizeIds=[node])
               for at, node in [(0.5, "text1"), (1.0, "text1"), (1.5, "text2"), (2.5, "text3")]]
    return SimpleNamespace(revision=job_id, visual_report=SimpleNamespace(status=status, findings=list(findings), samples=samples))


def run(fake: LessonTools, **options):
    request = PipelineRequest(graph={"nodes": [], "edges": []}, prompt="Explain the derivative of x squared at one",
                              projectId="p", sceneId="s")
    return Pipeline(request, fake.tools(), **options).run()


def claims(outcome) -> dict[str, dict]:
    return {claim["id"]: claim for beat in outcome.state["beats"] for claim in beat.get("claims", [])}


def problems(outcome) -> list[str]:
    return [problem["kind"] for problem in outcome.state["lesson"]["problems"]]


def _with_parameters(scene, node_id, **changes):
    nodes = [node.model_copy(update={"parameters": {**node.parameters, **changes}}) if node.id == node_id else node
             for node in scene.graph.nodes]
    return scene.model_copy(update={"graph": scene.graph.model_copy(update={"nodes": nodes})})


def test_repairs_cannot_change_user_blocks_or_the_checker():
    user = {"id": "user", "componentId": "typography.text", "parameters": {"text": "Original", "x": 1}}
    check = {"id": "check_claim", **copy.deepcopy(CHECK)}
    fake = LessonTools()
    pipeline = Pipeline(PipelineRequest(graph={"nodes": [user]}, prompt="Check the derivative"), fake.tools())
    candidate = pipeline.scene.model_copy(deep=True)
    candidate.graph.nodes.append(GraphNode.model_validate(check))
    assert pipeline._repair_conflict(candidate, _with_parameters(candidate, "user", x=2))
    assert pipeline._repair_conflict(candidate, _with_parameters(candidate, "check_claim", expected="3*x"))
    assert pipeline._repair_conflict(candidate, _with_parameters(candidate, "check_claim", expression="2*x**2"))
    assert pipeline._repair_conflict(candidate, _with_parameters(candidate, "user", text="Changed"))


def test_deterministic_repair_uses_a_fresh_vision_review():
    fake = LessonTools(vision=[[], [None]])
    finding = VisualFinding(code="visual.label_clipping", message="Label is clipped.", resolution="Move the label.",
                            time=1.0, nodeId="text1", evidence="native_bounds")
    tools = dataclasses.replace(fake.tools(),
        manifest=lambda job_id: lesson_manifest(job_id, findings=[finding] if job_id == "job-1" else ()),
        visual_repair=lambda scene, manifest, index: _with_parameters(scene, "text1", x=2))
    pipeline = Pipeline(PipelineRequest(graph={"nodes": []}, prompt="Check the derivative"), tools)
    result = pipeline.run()
    assert fake.vision_calls == 2
    assert result.state["visionAfterRepair"]["status"] == "needs_revision"
    assert result.state["lesson"]["status"] == "flagged"
    assert result.state["repairChecks"][0]["outcome"] == "fixed"


# -- claims and lesson status ---------------------------------------------------------------------------------------

def test_claims_get_stable_ids_and_the_beat_asks_for_named_objects():
    storyboard = MathStoryboard.model_validate(LESSON).normalized()
    assert [claim.id for claim in storyboard.beats[1].claims] == ["slope_c1", "slope_c2"]
    prompt = beat_prompt(storyboard, 1)
    assert "Show claim on node text2: d/dx(x**2) = 2*x" in prompt
    assert "The pipeline supplies claim check blocks" in prompt


def test_each_claim_reports_its_own_outcome_and_check():
    outcome = run(LessonTools())
    by_id = claims(outcome)
    assert by_id["slope_c1"]["outcome"] == "verified" and by_id["slope_c1"]["checkNodeId"] == "check_slope_c1"
    # The same beat's second claim has no check: it is not reported as verified because another claim in the beat is.
    assert by_id["slope_c2"]["outcome"] == "unsupported" and by_id["slope_c2"]["checkNodeId"] is None
    assert by_id["value_c1"]["outcome"] == "unsupported"
    assert "No supported typed check" in by_id["value_c1"]["detail"]
    assert all("verifies" not in beat for beat in outcome.state["beats"])
    lesson = outcome.state["lesson"]
    assert lesson["status"] == "complete" and lesson["problems"] == []
    assert lesson["claims"] == {"verified": 1, "disproved": 0, "unsupported": 2, "skipped": 0}
    assert by_id["slope_c1"]["presentation"] == {"status": "observed", "objectIds": ["text2"], "time": 1.5}
    assert outcome.summary.startswith("Derivative of x squared: 3 of 3 beats built; claims 1 verified, 0 disproved, 2 not checked")


def test_an_unrelated_generated_check_gets_no_credit():
    by_id = claims(run(LessonTools(check_id="slope_check")))
    assert by_id["slope_c1"]["checkNodeId"] == "check_slope_c1" and by_id["slope_c1"]["outcome"] == "verified"
    assert by_id["slope_c2"]["checkNodeId"] is None


def test_a_passing_check_for_a_different_statement_never_verifies_the_claim():
    lesson = copy.deepcopy(LESSON)
    lesson["beats"][1]["claims"][0]["statement"] = "d/dx(x**2) = 3*x"
    outcome = run(LessonTools(check_id="check_slope_c1", storyboard=lesson))
    claim = claims(outcome)["slope_c1"]
    assert claim["checkNodeId"] is None and claim["outcome"] == "unsupported"
    assert "different statement" in claim["detail"]
    assert outcome.state["lesson"]["status"] == "partial" and "claim_unverified" in problems(outcome)


@pytest.mark.parametrize("check_id", ["check_slope_c1", "some_check"])
def test_an_unbound_failed_generated_check_cannot_disprove_the_claim(check_id):
    outcome = run(LessonTools(disprove_first=True, check_id=check_id))
    assert claims(outcome)["slope_c1"]["outcome"] == "verified"
    assert outcome.state["lesson"]["status"] == "partial" and problems(outcome) == ["check_failed"]
    failed = outcome.state["lesson"]["problems"][0]
    assert failed["claimId"] is None and "not 3*x" in failed["detail"]


def test_a_dropped_beat_is_reported_and_its_claims_are_skipped_but_the_lesson_stays_reviewable():
    outcome = run(LessonTools(drop=frozenset({3})))
    assert [beat["status"] for beat in outcome.state["beats"]] == ["lowered", "lowered", "failed"]
    assert claims(outcome)["value_c1"]["outcome"] == "skipped"
    assert problems(outcome) == ["beat_dropped"]
    dropped = outcome.state["lesson"]["problems"][0]
    assert dropped["beatId"] == "value" and "non-empty text" in dropped["detail"]
    # The built beats are still proposed as an editable scene.
    assert {"text1", "text2", "check_slope_c1"} <= {node.id for node in outcome.candidate.graph.nodes}


def test_a_dropped_first_beat_no_longer_ends_the_run_but_no_built_beat_does():
    outcome = run(LessonTools(drop=frozenset({1})))
    assert [beat["status"] for beat in outcome.state["beats"]] == ["failed", "lowered", "lowered"]
    assert problems(outcome) == ["beat_dropped", "claim_unseen"]
    with pytest.raises(HTTPException) as raised:
        run(LessonTools(drop=frozenset({1, 2, 3})))
    assert raised.value.status_code == 422 and "No storyboard beat could be built" in raised.value.detail


def test_a_dropped_beat_a_failed_check_and_a_missing_preview_are_distinct_problems():
    outcome = run(LessonTools(drop=frozenset({3}), disprove_first=True, render_status="failed"))
    # One entry per problem, in storyboard order, then the preview.
    assert problems(outcome) == ["claim_unseen", "check_failed", "beat_dropped", "preview_missing"]
    assert outcome.preview_job_id is None
    missing = next(problem for problem in outcome.state["lesson"]["problems"] if problem["kind"] == "preview_missing")
    assert "failed" in missing["detail"]
    assert "no preview" in outcome.summary and "1 beat(s) not built" in outcome.summary


def test_a_hold_does_not_pass_as_a_requested_reveal():
    fake = LessonTools()
    generate = fake.generate

    def hold_instead(request):
        if request.prompt.startswith("Beat 2/"):
            scene = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)
            return _append(scene, [{"id": "hold", "componentId": "animation.wait"}], [], ["hold"])
        return generate(request)

    fake.generate = hold_instead
    outcome = run(fake)
    beat = outcome.state["beats"][1]
    assert beat["status"] == "failed" and beat["attempts"] == 2
    assert "only waits" in beat["detail"]
    assert claims(outcome)["slope_c1"]["outcome"] == "skipped"


def test_a_required_claim_with_a_missing_label_triggers_a_targeted_retry():
    fake = LessonTools()
    generate = fake.generate
    prompts = []

    def rename_label_in_first_attempt(request):
        result = generate(request)
        if not request.prompt.startswith("Beat 2/"):
            return result
        prompts.append(request.prompt)
        if len(prompts) == 1:
            node = next(node for node in result.graph.nodes if node.id == "text2")
            node.id = "different_label"
            next(edge for edge in result.graph.edges if edge.source == "text2").source = node.id
        return result

    fake.generate = rename_label_in_first_attempt
    outcome = run(fake)
    assert len(prompts) == 2 and "Bind required claim slope_c1" in prompts[1]
    assert claims(outcome)["slope_c1"]["outcome"] == "verified"


def test_a_missing_presentation_object_does_not_hide_the_proof_or_complete_the_lesson():
    lesson = copy.deepcopy(LESSON)
    first, claim_beat, _ = lesson["beats"]
    first["objects"][0].update(id="slope_guide", description="Show a guide alongside the graph")
    claim_beat["claims"][0]["objectIds"] = ["slope_guide"]
    fake = LessonTools(storyboard=lesson)
    prompts = []

    def generate(request):
        prompts.append(request.prompt)
        return fake.generate(request)

    request = PipelineRequest(graph={"nodes": [], "edges": []}, prompt="Explain the derivative of x squared")
    outcome = Pipeline(request, dataclasses.replace(fake.tools(), generate=generate)).run()
    assert "Build these exact object IDs now for later required claims: slope_guide" in prompts[0]
    assert "Create these missing objects in this beat for later required claims: slope_guide" in prompts[1]
    proof = claims(outcome)["slope_c1"]
    assert proof["outcome"] == "verified" and proof["checkNodeId"] == "check_slope_c1"
    assert proof["presentation"] == {"status": "not_observed", "objectIds": ["text2", "slope_guide"],
                                      "missingObjectIds": ["slope_guide"]}
    assert outcome.state["lesson"]["status"] == "partial" and problems(outcome) == ["claim_unseen"]


def test_a_later_limit_claim_retries_the_earlier_plot_with_the_exact_expression():
    storyboard = copy.deepcopy(LESSON)
    first, second, _ = storyboard["beats"]
    first["objects"][0].update(id="curve", role="curve", componentHint="geometry.function_graph")
    first["actions"][0].update(verb="trace", targets=["curve"])
    second["claims"] = [{"kind": "limit", "statement": "lim x→0 sin(x)/x = 1", "objectIds": ["text2"],
                         "check": {"operation": "limit", "expression": "sin(x)/x", "expected": "1",
                                   "point": 0, "direction": "both", "subjectId": "curve"}}]
    fake = LessonTools(storyboard=storyboard)
    prompts = []

    def generate(request):
        if not request.prompt.startswith("Beat 1/"):
            return fake.generate(request)
        prompts.append(request.prompt)
        expression = "sin(sqrt(x**2+1e-12))/sqrt(x**2+1e-12)" if len(prompts) == 1 else "sin(x)/x"
        scene = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)
        return _append(scene, [{"id": "curve", "componentId": "geometry.function_graph",
                                "parameters": {"expression": expression}},
                               {"id": "trace", "componentId": "animation.create"}],
                       [{"id": "plot", "source": "curve", "target": "trace"}], ["trace"])

    def manifest(job_id):
        report = lesson_manifest(job_id)
        report.visual_report.samples[2].framed_object_ids.append("curve")
        return report

    request = PipelineRequest(graph={"nodes": [], "edges": []}, prompt="Show the limit of sin(x)/x as x approaches 0")
    outcome = Pipeline(request, dataclasses.replace(fake.tools(), generate=generate, manifest=manifest)).run()
    assert len(prompts) == 2
    assert "Build curve using the exact math for this later claim: lim x→0 sin(x)/x = 1" in prompts[0]
    assert "The linked Function Graph plots a different expression" in prompts[1]
    assert next(node for node in outcome.candidate.graph.nodes if node.id == "curve").parameters["expression"] == "sin(x)/x"
    assert claims(outcome)["slope_c1"]["outcome"] == "verified"


# -- renders are owned by the run ---------------------------------------------------------------------------------

def test_stop_during_a_render_cancels_that_render_and_propagates():
    fake = LessonTools(render_status="running", stop_after_waits=3)
    with pytest.raises(HTTPException) as raised:
        run(fake)
    assert raised.value.status_code == 409
    assert fake.renders == ["job-1"] and fake.cancelled == ["job-1"]


def test_a_render_past_its_deadline_is_cancelled_and_the_lesson_has_no_preview():
    fake = LessonTools(render_status="running", clock_step=50)
    outcome = run(fake, repair_rounds=0, render_deadline_seconds=120)
    assert fake.cancelled == ["job-1"]
    assert outcome.state["preview"]["status"] == "timeout" and outcome.preview_job_id is None
    assert problems(outcome) == ["claim_unseen", "preview_missing"]


# -- repairs are re-checked --------------------------------------------------------------------------------------

def test_a_repaired_finding_that_is_gone_on_the_confirming_render_is_recorded_as_fixed():
    fake = LessonTools(vision=[["text1"], []])
    outcome = run(fake)
    assert len(fake.renders) == 2 and fake.vision_calls == 2
    [check] = outcome.state["repairChecks"]
    assert check["source"] == "vision" and check["nodeId"] == "text1" and check["outcome"] == "fixed"
    assert outcome.state["visionAfterRepair"]["status"] == "clear"


def test_a_repaired_finding_that_is_still_there_is_recorded_as_remaining():
    outcome = run(LessonTools(vision=[["text1"], ["text1"]]))
    [check] = outcome.state["repairChecks"]
    assert check["outcome"] == "remains" and "again" in check["detail"]


def test_a_clear_review_on_another_frame_does_not_clear_the_original_finding():
    fake = LessonTools(vision=[["text1"], []])
    original_vision = fake.vision

    def vision(manifest, objective):
        result = original_vision(manifest, objective)
        result.frames = [SimpleNamespace(time=1.0 if fake.vision_calls == 1 else 2.0)]
        return result

    fake.vision = vision
    outcome = run(fake)
    assert outcome.state["repairChecks"][0]["outcome"] == "unchecked"
    assert outcome.state["visionAfterRepair"]["issues"][0]["unconfirmed"] is True
    assert outcome.state["lesson"]["status"] == "flagged"


def test_an_inconclusive_confirming_review_does_not_make_the_lesson_complete():
    fake = LessonTools(vision=[["text1"], []])
    original_vision = fake.vision

    def vision(manifest, objective):
        result = original_vision(manifest, objective)
        if fake.vision_calls == 2:
            result.status = "inconclusive"
        return result

    fake.vision = vision
    outcome = run(fake)
    assert outcome.state["lesson"]["status"] == "flagged"
    assert outcome.state["lesson"]["visualReview"] == "inconclusive"
    assert "visual_review_unconfirmed" in problems(outcome)
    assert outcome.state["repairChecks"][0]["outcome"] == "unchecked"


def test_a_finding_still_reported_on_the_final_review_makes_the_lesson_need_review():
    # From a live run: the review of the confirming render reported a second parabola beside the axes, with no block,
    # and the lesson was still called complete.
    remains = run(LessonTools(vision=[["text1"], ["text1", None]]))
    assert remains.state["lesson"]["status"] == "flagged"
    flagged = [problem for problem in remains.state["lesson"]["problems"] if problem["kind"] == "review_flagged"]
    assert [(problem["nodeId"], problem["detail"]) for problem in flagged] == [
        ("text1", "text1 overlaps another label."), (None, "A curve overlaps another label.")]
    assert remains.summary.startswith("Needs review. ") and "2 review finding(s) open" in remains.summary
    # Without a repair, the first review is the review of the proposed preview; a finding with no block cannot be repaired.
    unrepaired = run(LessonTools(vision=[[None]]))
    assert unrepaired.state["lesson"]["status"] == "flagged" and "repairChecks" not in unrepaired.state
    # A repaired finding that is gone leaves a complete lesson.
    assert run(LessonTools(vision=[["text1"], []])).state["lesson"]["status"] == "complete"


def test_a_partial_lesson_stays_partial_and_also_lists_review_findings():
    outcome = run(LessonTools(drop=frozenset({3}), vision=[[None]]))
    assert outcome.state["lesson"]["status"] == "partial"
    assert problems(outcome) == ["beat_dropped", "review_flagged"]
    assert outcome.summary.startswith("Partial lesson. ") and "1 review finding(s) open" in outcome.summary


def test_a_repair_whose_confirming_render_failed_is_unchecked():
    fake = LessonTools(vision=[["text1"]])
    original = fake.job
    fake.job = lambda job_id: original(job_id) if job_id == "job-1" else SimpleNamespace(status="failed", diagnostics=[])
    outcome = run(fake)
    [check] = outcome.state["repairChecks"]
    assert check["outcome"] == "unchecked" and "did not finish" in check["detail"]


# -- the API: safe start, Stop and timeout --------------------------------------------------------------------------

ONE_BEAT = {**LESSON, "beats": [_beat("only", "Draw a circle", [])]}


class CircleProvider:
    def storyboard(self, prompt, candidates, evidence, scene):
        return ONE_BEAT

    def generate(self, prompt, candidates, graph, timeline, evidence):
        return GeneratedGraphAddition.model_validate({
            "nodes": [{"id": "circle", "componentId": "geometry.circle", "parameters": []},
                      {"id": "draw", "componentId": "animation.create", "parameters": []}],
            "edges": [{"source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
            "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}], "summary": "Draw a circle.",
        })


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", "openai")
    monkeypatch.setenv("MANIM_STUDIO_PIPELINE_VISION", "off")
    with TestClient(app) as test_client:
        yield test_client


def _body(run_id: str | None = None) -> dict:
    body = {"graph": {"nodes": [], "edges": []}, "prompt": "Draw a circle and animate it", "projectId": "p1", "sceneId": "s1"}
    return {**body, "runId": run_id} if run_id else body


def _wait_for(client, run_id: str, predicate, seconds: float = 30) -> dict:
    deadline = time.monotonic() + seconds
    while True:
        current = client.get(f"/api/ai/proposal-runs/{run_id}").json()
        if predicate(current) or time.monotonic() > deadline:
            return current
        time.sleep(0.05)


def test_a_retried_start_returns_the_same_run_and_starts_it_once(client, monkeypatch):
    submit = Mock()
    monkeypatch.setattr(api_support.pipeline_executor, "submit", submit)
    run_id = str(uuid4())
    started = time.monotonic()
    first = client.post("/api/ai/pipeline-runs", json=_body(run_id))
    # The run is recorded before dispatch, so a worker that has not started yet is not a 503.
    assert first.status_code == 202, first.text
    assert first.json()["id"] == run_id and first.json()["status"] == "created" and time.monotonic() - started < 5
    retry = client.post("/api/ai/pipeline-runs", json=_body(run_id))
    assert retry.status_code == 202 and retry.json()["id"] == run_id
    submit.assert_called_once()
    assert submit.call_args.args[1] == run_id


def test_starts_are_capped_so_the_queue_is_bounded(client, monkeypatch):
    monkeypatch.setattr(api_support.pipeline_executor, "submit", Mock())
    monkeypatch.setenv("MANIM_STUDIO_PIPELINE_MAX_ACTIVE", "2")
    for _ in range(2):
        assert client.post("/api/ai/pipeline-runs", json=_body(str(uuid4()))).status_code == 202
    refused = client.post("/api/ai/pipeline-runs", json=_body(str(uuid4())))
    assert refused.status_code == 429 and "already being created" in refused.json()["detail"]
    # A stopped run frees its place.
    active = [record for record in _records() if record.context.get("mode") == "pipeline"]
    client.post(f"/api/ai/proposal-runs/{active[0].id}/stop", json={"status": "cancelled"})
    assert client.post("/api/ai/pipeline-runs", json=_body(str(uuid4()))).status_code == 202


def _records() -> list[ProposalRunRecord]:
    with session_scope() as session:
        records = session.query(ProposalRunRecord).all()
        session.expunge_all()
        return records


def _running_render_tools(cancel: Mock):
    from app.routers import pipeline as pipeline_routes

    original = pipeline_routes.build_tools

    def tools(request, provider):
        return dataclasses.replace(
            original(request, provider), render=lambda scene, compiled, analysis: "job-live",
            job=lambda job_id: SimpleNamespace(status="running", diagnostics=[]),
            manifest=lambda job_id: None, sleep=lambda seconds: time.sleep(0.05), cancel=cancel)

    return patch.object(pipeline_routes, "build_tools", side_effect=tools)


def test_stop_during_a_render_cancels_it_and_the_run_never_publishes(client):
    cancel = Mock()
    run_id = str(uuid4())
    with (patch("app.routers.ai.configured_provider", return_value=CircleProvider()),
          patch("app.model_gateway.resolve_openai_model"), _running_render_tools(cancel),
          patch.object(api_support.render_manager, "cancel", cancel)):
        assert client.post("/api/ai/pipeline-runs", json=_body(run_id)).status_code == 202
        rendering = _wait_for(client, run_id, lambda run: (run.get("pipeline") or {}).get("renders") == ["job-live"])
        assert rendering["status"] == "rendering_preview", rendering
        stopped = client.post(f"/api/ai/proposal-runs/{run_id}/stop", json={"status": "cancelled"})
        assert stopped.json()["status"] == "cancelled"
        # The stop endpoint cancels the render it can see; the pipeline thread cancels it too when it notices the stop.
        deadline = time.monotonic() + 10
        while cancel.call_count < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
    assert [call.args[0] for call in cancel.call_args_list] == ["job-live", "job-live"]
    final = client.get(f"/api/ai/proposal-runs/{run_id}").json()
    assert final["status"] == "cancelled" and final["proposal"] is None and final["candidateRenderJobId"] is None


def test_a_run_that_times_out_during_a_render_cancels_it_and_reports_the_timeout(client):
    cancel = Mock()
    run_id = str(uuid4())
    with (patch("app.routers.ai.configured_provider", return_value=CircleProvider()),
          patch("app.model_gateway.resolve_openai_model"), _running_render_tools(cancel)):
        assert client.post("/api/ai/pipeline-runs", json=_body(run_id)).status_code == 202
        _wait_for(client, run_id, lambda run: (run.get("pipeline") or {}).get("renders") == ["job-live"])
        with session_scope() as session:
            session.get(ProposalRunRecord, run_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        deadline = time.monotonic() + 10
        while not cancel.called and time.monotonic() < deadline:
            time.sleep(0.05)
    cancel.assert_called_once_with("job-live")
    final = client.get(f"/api/ai/proposal-runs/{run_id}").json()
    assert final["status"] == "budget_exhausted" and final["failureStatus"] == 408 and final["proposal"] is None


@pytest.mark.parametrize("candidates", [[], ["first", "second"]])
def test_only_known_live_pipeline_owners_schedule_one_early_rescan(candidates):
    from app.routers import pipeline

    with (
        patch.object(pipeline, "interrupted_pipeline_candidates", return_value=candidates),
        patch.object(pipeline, "_pipeline_lease", side_effect=lambda _: nullcontext(False)),
        patch.object(api_support.render_manager.recovery_wakeup, "retry_after") as retry,
        patch.object(pipeline, "interrupt_pipeline_run") as interrupt,
    ):
        pipeline.recover_interrupted_runs()

    interrupt.assert_not_called()
    if candidates:
        retry.assert_called_once_with(1.0)
    else:
        retry.assert_not_called()


def test_interrupted_process_releases_its_run_and_unpublished_render(client):
    run_id, job_id = str(uuid4()), str(uuid4())
    child_code = """
import sys
import time
from datetime import UTC, datetime

from app.db import session_scope
from app.models import RenderJobRecord
from app.pipeline.orchestrator import PipelineRequest
from app.proposal_runs import active_pipeline_render_owner, create_proposal_run
from app.routers.pipeline import _pipeline_lease

run_id, job_id = sys.argv[1:]
with _pipeline_lease(run_id) as owned:
    assert owned
    request = PipelineRequest(graph={"nodes": []}, prompt="Draw a circle", projectId="p1", sceneId="s1")
    create_proposal_run(run_id, request, mode="pipeline")
    with session_scope() as session:
        active_pipeline_render_owner(session, run_id)
        now = datetime.now(UTC)
        session.add(RenderJobRecord(id=job_id, quality="preview", status="running", task_id="fixture-worker",
                                    created_at=now, updated_at=now, logs_path="fixture.log",
                                    request_data={"pipelineRunId": run_id}))
    print("ready", flush=True)
    time.sleep(60)
"""
    with subprocess.Popen([sys.executable, "-c", child_code, run_id, job_id], stdout=subprocess.PIPE, text=True) as child:
        try:
            assert child.stdout is not None and child.stdout.readline().strip() == "ready"
            from app.routers.pipeline import recover_interrupted_runs

            recover_interrupted_runs()
            assert client.get(f"/api/ai/proposal-runs/{run_id}").json()["status"] == "created"
            assert client.get(f"/api/renders/{job_id}").json()["status"] == "running"
        finally:
            child.terminate()
            child.wait(timeout=10)
    # A process that died cannot wake the recovery scan, so the periodic one finds its work.
    failed = _wait_for(client, run_id, lambda run: run["status"] == "failed", seconds=FALLBACK_SECONDS + 5)
    assert failed["failureStatus"] == 503 and failed["proposal"] is None
    assert "API stopped" in failed["pipeline"]["error"]
    deadline = time.monotonic() + 5
    while client.get(f"/api/renders/{job_id}").json()["status"] != "cancelled" and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.get(f"/api/renders/{job_id}").json()["status"] == "cancelled"
    retry = client.post("/api/ai/pipeline-runs", json=_body(run_id)).json()
    assert retry["status"] == "failed" and retry["proposal"] is None


# -- checks planned in the storyboard ------------------------------------------------------------------------------

def test_a_planned_check_that_disproves_its_claim_keeps_the_lesson_editable():
    lesson = copy.deepcopy(LESSON)
    claim = lesson["beats"][1]["claims"][0]
    claim["statement"] = "d/dx(x**2) = 3*x"
    claim["check"]["expected"] = "3*x"
    outcome = run(LessonTools(storyboard=lesson))
    checked = claims(outcome)["slope_c1"]
    assert checked["outcome"] == "disproved" and "d/dx(x**2) = 3*x is false" in checked["detail"]
    assert "check_slope_c1" not in {node.id for node in outcome.candidate.graph.nodes}
    assert outcome.preview_job_id is not None and problems(outcome) == ["check_failed"]


def test_a_generated_node_cannot_impersonate_the_server_check():
    outcome = run(LessonTools(check_id="check_slope_c1"))
    claim = claims(outcome)["slope_c1"]
    assert claim["outcome"] == "verified" and claim["checkNodeId"] == "check_slope_c1-typed-1"


def test_math_proof_without_frames_in_the_claim_beat_is_partial():
    fake = LessonTools()
    tools = dataclasses.replace(fake.tools(), manifest=lambda job_id: SimpleNamespace(
        revision=job_id, visual_report=SimpleNamespace(status="complete", findings=[], samples=[
            SimpleNamespace(time=.5, framed_object_ids=["text2"], label_size_ids=["text2"]),
        ])))
    outcome = Pipeline(PipelineRequest(graph={"nodes": []}, prompt="Show the derivative"), tools).run()
    claim = claims(outcome)["slope_c1"]
    assert claim["outcome"] == "verified" and claim["presentation"]["status"] == "not_observed"
    assert outcome.state["lesson"]["status"] == "partial" and problems(outcome) == ["claim_unseen"]


@pytest.mark.parametrize(("operation", "kind", "statement", "component", "parameters", "point", "interval"), [
    ("derivative_at", "derivative", "d/dx(x**2) at x = 1 is 2", "plot.tangent_at_x", {"at_x": 1}, 1, None),
    ("limit", "limit", "lim x\u21920 sin(x)/x = 1", "geometry.function_graph", {"expression": "sin(x)/x"}, 0, None),
    ("definite_integral", "integral", "integral of x from 0 to 2 = 2", "plot.integral_area", {"expression": "x"}, None, [0, 2]),
])
def test_calc_claims_bind_the_typed_expression_and_scene_inputs(operation, kind, statement, component, parameters, point, interval):
    expression = {"derivative_at": "x**2", "limit": "sin(x)/x", "definite_integral": "x"}[operation]
    claim = MSIRClaim.model_validate({"kind": kind, "statement": statement, "check": {
        "operation": operation, "expected": "1" if operation == "limit" else "2", "expression": expression,
        "subjectId": "subject", "point": point, "interval": interval,
    }})
    tangent = operation == "derivative_at"
    nodes = [{"id": "subject", "componentId": component, "parameters": parameters}]
    edges = []
    if tangent:
        nodes.append({"id": "curve", "componentId": "geometry.function_graph", "parameters": {"expression": expression}})
        edges.append({"id": "anchor", "source": "curve", "target": "subject", "targetHandle": "graph"})
    scene = GraphRequest.model_validate({"graph": {"nodes": nodes, "edges": edges}})
    binding = bind_claim(claim, scene)
    assert binding.object_ids == (("subject", "curve") if tangent else ("subject",))
    if tangent or operation == "limit":
        assert binding.function_id == ("curve" if tangent else "subject")
    with pytest.raises(ValueError, match="different expression|claimed expression"):
        bind_claim(claim, _with_parameters(scene, "curve" if tangent else "subject", expression="2*x**2"))
