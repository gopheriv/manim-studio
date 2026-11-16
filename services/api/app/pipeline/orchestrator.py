"""The AI animation pipeline: prompt -> storyboard (MSIR) -> blocks -> compile -> visual twin -> preview render ->
deterministic visual checks and GPT Vision -> targeted repair -> one candidate for review.

Every model output is validated, every edit goes through the registry and compiler, and repairs are bounded by
round counts and the run's model budget. The orchestrator only coordinates; the existing generator, corrective
repair, renderer, visual assessment and vision review do the work through injected tools, so it can be tested
without a model or Manim.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from pydantic import Field, ValidationError

from ..ai import ProviderUnavailable
from ..compiler import compile_analysis
from ..ir import migrate_editor_scene
from ..render_identity import ArtifactManifest
from ..retrieval.knowledge import evidence_package, knowledge_index
from ..schemas import (
    CompileResult,
    GenerateGraphRequest,
    GraphGenerationResponse,
    GraphRequest,
    RenderJobResponse,
    ValidationIssue,
)
from ..visual.vision_review import VisionReview
from .msir import MathStoryboard, beat_prompt
from .visual_twin import TwinReport, auto_fix, run_twin, to_issues

TERMINAL = {"succeeded", "failed", "cancelled"}
STOPPING = {409, 429}  # run stopped / budget exhausted: never swallowed


def _rejection_reason(detail: Any) -> str:
    """A short, model-readable reason from a generator rejection (issue list or message)."""
    if isinstance(detail, list):
        messages = [item.get("message", "") if isinstance(item, dict) else str(item) for item in detail]
        nodes = [item.get("nodeId") for item in detail if isinstance(item, dict) and item.get("nodeId")]
        text = "; ".join(message for message in messages if message)
        return f"{text} (blocks: {', '.join(dict.fromkeys(nodes))})" if nodes else text
    return " ".join(str(detail).split())


def _reraise_stop(error: Exception) -> None:
    if isinstance(error, HTTPException) and error.status_code in STOPPING:
        raise error
VISION_LAYOUT_TYPES = {"clipping", "unreadable_label", "overlap", "layout"}
ADJUSTABLE = ("x", "y", "font_size", "radius", "width", "height", "side", "scale", "x_length", "y_length",
              "direction", "buff")


class PipelineRequest(GraphRequest):
    prompt: str = Field(min_length=5, max_length=1200)
    project_id: str | None = Field(default=None, alias="projectId", max_length=160)
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)


@dataclass
class PipelineTools:
    provider: Any
    generate: Callable[[GenerateGraphRequest], GraphGenerationResponse]
    local_repair: Callable[[GraphRequest, list[ValidationIssue], str], tuple[GraphRequest, str]]
    render: Callable[[GraphRequest, CompileResult, Any], str]
    job: Callable[[str], RenderJobResponse | None]
    manifest: Callable[[str], ArtifactManifest | None]
    visual_repair: Callable[[GraphRequest, ArtifactManifest, int], GraphRequest | None]
    vision: Callable[[ArtifactManifest, str], VisionReview | None] | None
    checkpoint: Callable[[str, dict[str, Any]], None]
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


@dataclass
class PipelineOutcome:
    candidate: GraphRequest
    summary: str
    state: dict[str, Any]
    preview_job_id: str | None
    evidence_ids: list[str] = field(default_factory=list)
    retrieved: list[dict[str, Any]] = field(default_factory=list)


class Pipeline:
    def __init__(self, request: PipelineRequest, tools: PipelineTools, *, repair_rounds: int = 2,
                 render_deadline_seconds: float = 300) -> None:
        self.request = request
        self.tools = tools
        self.repair_rounds = max(0, repair_rounds)
        self.render_deadline_seconds = render_deadline_seconds
        self.state: dict[str, Any] = {"stage": "storyboarding", "beats": [], "repairs": [], "autoFixes": [], "log": []}
        self.scene = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)
        self.evidence_ids: list[str] = []
        self.retrieved: dict[str, dict[str, Any]] = {}

    # -- bookkeeping -------------------------------------------------------------------------------------------
    def _enter(self, stage: str) -> float:
        self.state["stage"] = stage
        self.tools.checkpoint(stage, self.state)
        return self.tools.clock()

    def _log(self, stage: str, started: float, outcome: str, detail: str = "") -> None:
        self.state["log"].append({"stage": stage, "durationMs": round((self.tools.clock() - started) * 1000),
                                  "outcome": outcome, "detail": detail[:400]})

    def _analysis(self, scene: GraphRequest):
        return migrate_editor_scene(scene.graph, scene.timeline, scene.scene,
                                    project_id=self.request.project_id, scene_id=self.request.scene_id)

    def _repair(self, stage: str, scene: GraphRequest, issues: list[ValidationIssue]) -> GraphRequest | None:
        if not issues:
            return None
        try:
            repaired, summary = self.tools.local_repair(scene, issues, self.request.prompt)
        except (HTTPException, ProviderUnavailable, ValueError) as error:
            _reraise_stop(error)
            detail = error.detail if isinstance(error, HTTPException) else str(error)
            self.state["repairs"].append({"stage": stage, "outcome": "failed", "issues": [issue.message for issue in issues[:6]],
                                          "detail": str(detail)[:300]})
            return None
        self.state["repairs"].append({"stage": stage, "outcome": "applied", "issues": [issue.message for issue in issues[:6]],
                                      "summary": summary[:300]})
        return repaired

    # -- stages ------------------------------------------------------------------------------------------------
    def storyboard(self) -> MathStoryboard:
        started = self._enter("storyboarding")
        existing = tuple(dict.fromkeys(node.component_id for node in self.scene.graph.nodes))
        matched = knowledge_index.generation_candidates(self.request.prompt, existing)
        for result in matched:
            self.retrieved.setdefault(result["component"]["id"], result)
        evidence = evidence_package(matched, limit=8)
        self.evidence_ids.extend(item["recordId"] for item in evidence)
        planner = getattr(self.tools.provider, "storyboard", None)
        if not callable(planner):
            raise HTTPException(status_code=503, detail="The configured model provider cannot plan storyboards.")
        try:
            raw = planner(self.request.prompt, [result["component"] for result in matched], evidence,
                          self.scene.scene.model_dump(mode="json", by_alias=True))
            storyboard = MathStoryboard.model_validate(raw).normalized()
        except ProviderUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except ValidationError as error:
            raise HTTPException(status_code=502, detail=f"The storyboard did not match MSIR: {error.errors()[0]['msg']}") from error
        self.state["storyboard"] = storyboard.model_dump(mode="json", by_alias=True)
        self._log("storyboarding", started, "ok", f"{len(storyboard.beats)} beats")
        return storyboard

    def lower(self, storyboard: MathStoryboard) -> None:
        started = self._enter("lowering")
        for index, beat in enumerate(storyboard.beats):
            before_nodes = {node.id for node in self.scene.graph.nodes}
            before_events = {event.id for event in self.scene.timeline}
            entry: dict[str, Any] = {"id": beat.id, "title": beat.title, "status": "lowering"}
            self.state["beats"].append(entry)
            self.tools.checkpoint("lowering", self.state)
            result = None
            feedback = ""
            for attempt in range(2):
                # One retry per beat, telling the model why the first attempt was rejected.
                prompt = beat_prompt(storyboard, index, limit=1200 - len(feedback)) + feedback
                request = GenerateGraphRequest(prompt=prompt, graph=self.scene.graph,
                                               timeline=self.scene.timeline, scene=self.scene.scene)
                try:
                    result = self.tools.generate(request)
                except HTTPException as error:
                    _reraise_stop(error)
                    reason = _rejection_reason(error.detail)
                    entry.update(status="failed", detail=reason[:300], attempts=attempt + 1)
                    feedback = f"\nThe previous attempt was rejected: {reason[:260]} Fix this and keep the other parts."
                    continue
                hidden = self._never_shown(result, before_nodes)
                entry["attempts"] = attempt + 1
                if not hidden or attempt == 1:
                    # A second attempt that still hides objects is kept: its verified content beats dropping the beat.
                    if hidden:
                        entry["hiddenObjects"] = hidden
                    break
                reason = (f"These new objects are never shown: {', '.join(hidden)}. Give each one an introducing animation "
                          "(animation.write for formulas and text, animation.create for shapes) with a timeline event in this beat.")
                feedback = f"\nThe previous attempt was rejected: {reason[:260]} Fix this and keep the other parts."
            if result is None:
                if index == 0:
                    raise HTTPException(status_code=422, detail=f"The first storyboard beat could not be built: {entry['detail']}")
                continue
            self.scene = GraphRequest(graph=result.graph, timeline=result.timeline, scene=self.scene.scene)
            self.evidence_ids.extend(result.evidence_ids)
            for item in result.retrieved_components:
                payload = item.model_dump(mode="json", by_alias=True)
                self.retrieved.setdefault(payload["component"]["id"], payload)
            new_events = [event for event in self.scene.timeline if event.id not in before_events]
            entry.update(status="lowered", summary=result.summary[:300],
                         nodeIds=[node.id for node in self.scene.graph.nodes if node.id not in before_nodes],
                         eventIds=[event.id for event in new_events],
                         start=min((event.start for event in new_events), default=None),
                         end=max((event.start + event.duration for event in new_events), default=None),
                         verifies=any(node.component_id.startswith("control.verify")
                                      for node in self.scene.graph.nodes if node.id not in before_nodes))
        lowered = sum(beat["status"] == "lowered" for beat in self.state["beats"])
        self._log("lowering", started, "ok" if lowered == len(storyboard.beats) else "partial",
                  f"{lowered}/{len(storyboard.beats)} beats lowered")

    def _never_shown(self, result: GraphGenerationResponse, before_nodes: set[str]) -> list[str]:
        """New objects in a generated beat that no animation ever shows (they would be invisible in the video)."""
        analysis = self._analysis(GraphRequest(graph=result.graph, timeline=result.timeline, scene=self.scene.scene))
        if analysis.ir is None:
            return []
        return list(dict.fromkeys(finding.node_id for finding in run_twin(analysis.ir).findings
                                  if finding.code == "twin.never_visible" and finding.node_id
                                  and finding.node_id not in before_nodes))

    def validate(self) -> CompileResult:
        started = self._enter("validating")
        for attempt in range(self.repair_rounds + 1):
            compiled = compile_analysis(self._analysis(self.scene))
            if compiled.valid and compiled.code:
                self.state["math"] = [finding.model_dump(mode="json", by_alias=True) for finding in compiled.math_findings]
                self._log("validating", started, "ok", f"compiled after {attempt} repair(s)")
                return compiled
            if attempt == self.repair_rounds or (repaired := self._repair("validating", self.scene, compiled.issues)) is None:
                break
            self.scene = repaired
        self._log("validating", started, "failed", "; ".join(issue.message for issue in compiled.issues[:3]))
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])

    def simulate(self) -> TwinReport:
        started = self._enter("simulating")
        history = []
        report = self._twin(self.scene)
        for round_number in range(self.repair_rounds + 1):
            history.append({"round": round_number, "passed": report.passed,
                            "errors": sum(item.severity == "error" for item in report.findings)})
            self.state["twin"] = report.model_dump(mode="json", by_alias=True)
            self.state["twinHistory"] = history
            if report.passed or round_number == self.repair_rounds:
                break
            fixed, changes = auto_fix(self.scene, report)
            if changes:
                self.state["autoFixes"].extend(changes)
                candidate = fixed
            else:
                candidate = self._repair("simulating", self.scene, to_issues(report, self.scene))
                if candidate is None:
                    break
            candidate_report = self._twin(candidate)
            # Keep an edit only when it reduces the twin's errors and still compiles.
            if (sum(item.severity == "error" for item in candidate_report.findings)
                    < sum(item.severity == "error" for item in report.findings)
                    and compile_analysis(self._analysis(candidate)).valid):
                self.scene, report = candidate, candidate_report
            else:
                break
        self._log("simulating", started, "passed" if report.passed else "findings",
                  f"{report.samples} samples, {len(report.findings)} findings, {len(report.gaps)} gaps")
        return report

    def _twin(self, scene: GraphRequest) -> TwinReport:
        analysis = self._analysis(scene)
        if analysis.ir is None:
            raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in analysis.validation.issues])
        return run_twin(analysis.ir)

    def preview(self) -> tuple[str | None, ArtifactManifest | None]:
        started = self._enter("rendering_preview")
        attempts = []
        for attempt in range(self.repair_rounds + 1):
            analysis = self._analysis(self.scene)
            compiled = compile_analysis(analysis)
            if not compiled.valid:
                break
            job_id = self.tools.render(self.scene, compiled, analysis)
            job = self._wait(job_id)
            attempts.append({"jobId": job_id, "status": job.status if job else "timeout", "irDigest": compiled.ir_digest})
            self.state["preview"] = {"jobId": job_id, "status": attempts[-1]["status"], "attempts": attempts}
            self.tools.checkpoint("rendering_preview", self.state)
            if job and job.status == "succeeded":
                # The verified manifest can be stored a moment after the job reports success.
                manifest = self.tools.manifest(job_id)
                for _ in range(40):
                    if manifest is not None:
                        break
                    self.tools.sleep(0.25)
                    manifest = self.tools.manifest(job_id)
                if manifest is None:
                    self.state["preview"]["detail"] = "The render succeeded but its verified manifest was not available."
                self._log("rendering_preview", started, "ok", f"attempt {attempt + 1}")
                return job_id, manifest
            runtime = [issue for issue in (job.diagnostics if job else []) if issue.node_id]
            if attempt == self.repair_rounds or (repaired := self._repair("rendering_preview", self.scene, runtime)) is None:
                break
            self.scene = repaired
        self._log("rendering_preview", started, "failed", attempts[-1]["status"] if attempts else "not compiled")
        return None, None

    def _wait(self, job_id: str) -> RenderJobResponse | None:
        deadline = self.tools.clock() + self.render_deadline_seconds
        job = self.tools.job(job_id)
        while job is not None and job.status not in TERMINAL and self.tools.clock() < deadline:
            self.tools.sleep(1.0)
            self.tools.checkpoint("rendering_preview", self.state)
            job = self.tools.job(job_id)
        return job if job is not None and job.status in TERMINAL else None

    def inspect(self, manifest: ArtifactManifest, storyboard: MathStoryboard) -> bool:
        """Apply deterministic visual repairs and vision findings. Returns True when the scene changed."""
        started = self._enter("inspecting")
        changed = False
        report = manifest.visual_report
        findings = report.findings if report else []
        self.state["visual"] = {"status": report.status if report else "unavailable",
                                "findings": [finding.model_dump(mode="json", by_alias=True) for finding in findings[:12]]}
        for index, _finding in enumerate(findings[:6]):
            repaired = self.tools.visual_repair(self.scene, manifest, index)
            if repaired is not None:
                self.scene = repaired
                self.state["repairs"].append({"stage": "inspecting", "outcome": "applied", "issues": [findings[index].message],
                                              "summary": "Deterministic visual repair from the rendered frames."})
                changed = True
                break
        if self.tools.vision is None:
            self.state["vision"] = {"status": "skipped", "detail": "Vision review is turned off or no model is configured."}
        else:
            objective = f"{storyboard.learning_goal} " + " ".join(f"[{beat.title}] {beat.narration}" for beat in storyboard.beats)
            try:
                review = self.tools.vision(manifest, objective[:600])
            except (ProviderUnavailable, HTTPException, RuntimeError, ValueError) as error:
                _reraise_stop(error)
                detail = error.detail if isinstance(error, HTTPException) else str(error)
                self.state["vision"] = {"status": "failed", "detail": str(detail)[:300]}
                review = None
            if review is not None:
                self.state["vision"] = {"status": review.status, "model": review.model,
                                        "issues": [issue.model_dump(mode="json", by_alias=True) for issue in review.issues]}
                issues = self._vision_issues(review)
                if not changed and (repaired := self._repair("inspecting", self.scene, issues)) is not None:
                    self.scene = repaired
                    changed = True
        self._log("inspecting", started, "changed" if changed else "ok")
        return changed

    def _vision_issues(self, review: VisionReview) -> list[ValidationIssue]:
        from ..registry import COMPONENT_BY_ID

        nodes = {node.id: node for node in self.scene.graph.nodes}
        issues = []
        for item in review.issues:
            node = nodes.get(item.node_id or "")
            if node is None or item.type not in VISION_LAYOUT_TYPES or item.severity == "low":
                continue
            adjustable = [name for name in ADJUSTABLE if name in COMPONENT_BY_ID[node.component_id]["parameters"]]
            if adjustable:
                issues.append(ValidationIssue(code="parameter.layout", message=f"Vision review: {item.description}"[:400],
                                              nodeId=node.id, parameters=adjustable, start=item.time))
        return issues[:12]

    def run(self) -> PipelineOutcome:
        storyboard = self.storyboard()
        self.lower(storyboard)
        self.validate()
        self.simulate()
        job_id, manifest = self.preview()
        if manifest is not None and self.inspect(manifest, storyboard):
            # One confirming render of the repaired scene so the reviewed candidate has a matching preview.
            self.validate()
            job_id, manifest = self.preview()
            if manifest is not None:
                report = manifest.visual_report
                self.state["visualAfterRepair"] = {"status": report.status if report else "unavailable",
                                                   "findings": len(report.findings) if report else None}
        lowered = [beat for beat in self.state["beats"] if beat["status"] == "lowered"]
        summary = f"{storyboard.title}: {len(lowered)} of {len(storyboard.beats)} beats"
        if self.state.get("twin") and not self.state["twin"]["passed"]:
            summary += "; visual twin still reports layout issues"
        if job_id is None:
            summary += "; the preview render did not succeed"
        return PipelineOutcome(candidate=self.scene, summary=summary[:500], state=self.state, preview_job_id=job_id,
                               evidence_ids=list(dict.fromkeys(self.evidence_ids))[:24],
                               retrieved=list(self.retrieved.values())[:24])
